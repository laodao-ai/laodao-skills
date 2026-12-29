'use strict';
// 用 stamp-page.py 产出真实页面，在浏览器里以 file:// 打开。不访问网络。
// 运行：node --test review-page/tests/dom/review_page_dom.test.js
// 找不到 Playwright 或浏览器起不来时跳过并说明。可用 NODE_PATH 指向别处已装的 node_modules。

const { describe, test, before, after } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { pathToFileURL } = require('node:url');

const SKILL = path.resolve(__dirname, '..', '..');
const FIXTURES = path.join(SKILL, 'tests', 'fixtures');
const PYTHON = process.env.REVIEW_PAGE_PYTHON || 'python3';

// 缺省 Chromium；设 REVIEW_PAGE_BROWSER=webkit 或 firefox 可换。
const BROWSER = process.env.REVIEW_PAGE_BROWSER || 'chromium';
let browserType = null;
let skip = false;
try { browserType = require('playwright')[BROWSER]; } catch (e) {
  skip = '没装 Playwright，真浏览器测试没有跑。在 tests/dom 里 npm install，或设 NODE_PATH 指向已装的 node_modules';
}

function script(name, args, cwd, input) {
  // 指向不存在的浏览器：这里不测登记时导出 PDF，不必每次都起一个浏览器。
  const env = { ...process.env, REVIEW_PAGE_CHROME: path.join(__dirname, 'no-such-browser') };
  return execFileSync(PYTHON, [path.join(SKILL, 'scripts', name), ...args], { cwd, input, env, encoding: 'utf-8', stdio: ['pipe', 'pipe', 'ignore'] });
}

// 要跳过时登记成 test 而不是 describe：整组跳过在汇总里显示「skipped 0」，看不出没跑。
(skip ? test : describe)('review-page 真浏览器', { skip }, () => {
  let browser, tmp, launchError = null;
  before(async () => {
    tmp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'review-page-dom-')));
    try {
      browser = await browserType.launch();
      console.log('浏览器：' + BROWSER + ' ' + browser.version());
    } catch (e) { launchError = String(e.message || e).split('\n')[0]; }
  });
  after(async () => {
    if (browser) await browser.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  });

  let count = 0;
  // 每个用例一个新仓、一个新的浏览器上下文。
  function makePage(args = ['--annotate'], edit = (html) => html) {
    const repo = path.join(tmp, 'repo' + (count += 1));
    fs.mkdirSync(repo);
    execFileSync('git', ['init', '-q'], { cwd: repo });
    fs.copyFileSync(path.join(FIXTURES, 'plan.md'), path.join(repo, 'plan.md'));
    const file = path.join(repo, 'garden.html');
    fs.writeFileSync(file, edit(fs.readFileSync(path.join(FIXTURES, 'garden.html'), 'utf-8')));
    if (args) script('stamp-page.py', [file, '--doc', '方案=plan.md', ...args], repo);
    return { repo, file, url: pathToFileURL(file).href, notes: path.join(repo, 'garden.review-notes.md') };
  }
  function browserTest(name, fn) {
    test(name, async (t) => {
      if (launchError) { t.skip(BROWSER + ' 起不来：' + launchError); return; }
      const contexts = [];
      // clipboard: 'ok' 记下写入的文字；'legacy' 只有 execCommand 能用；'reject' 两种都失败。
      const open = async (url, { width = 1280, clipboard = 'ok', init } = {}) => {
        const context = await browser.newContext({ viewport: { width, height: 800 } });
        contexts.push(context);
        await context.route(/^https?:/, (route) => route.abort());
        const page = await context.newPage();
        page.errors = [];
        page.on('pageerror', (e) => page.errors.push(String(e)));
        await page.addInitScript((mode) => {
          window.clip = [];
          const writeText = mode === 'ok' ? async (s) => { window.clip.push(s); } : async () => { throw new Error('denied'); };
          Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
          if (mode === 'reject') document.execCommand = () => false;
        }, clipboard);
        if (init) await page.addInitScript(init);
        await page.goto(url);
        return page;
      };
      try {
        await fn(open);
        for (const c of contexts) for (const p of c.pages()) assert.deepEqual(p.errors, []);
      } finally { for (const c of contexts) await c.close(); }
    });
  }

  // 从 from 的开头划选到 to 的末尾，可跨元素。
  async function select(page, from, to = from) {
    await page.evaluate(([a, b]) => {
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      const range = document.createRange();
      let started = false;
      while (walker.nextNode()) {
        const node = walker.currentNode;
        if (node.parentElement.closest('script, style')) continue;
        if (!started && node.data.includes(a)) { range.setStart(node, node.data.indexOf(a)); started = true; }
        if (started && node.data.includes(b)) {
          range.setEnd(node, node.data.indexOf(b) + b.length);
          getSelection().removeAllRanges();
          getSelection().addRange(range);
          return;
        }
      }
      throw new Error('页面里没有 ' + a + ' … ' + b);
    }, [from, to]);
  }
  async function addNote(page, comment, from, to) {
    await select(page, from, to);
    await page.locator('.fpa-annotate').click();
    await page.locator('.fpa-note-text').fill(comment);
    await page.locator('.fpa-note-text').press('Control+Enter');
    await page.locator('#fpa-note-dialog').waitFor({ state: 'hidden' });
  }
  const highlighted = (page, name) => page.evaluate((n) => [...(CSS.highlights.get(n) || [])].map(String), name);
  const openDrawer = (page) => page.locator('.fpa-toggle').click();
  async function copy(page, button = '.fpa-copy') {
    await page.locator(button).click();
    await page.locator('.fpa-copy-status', { hasText: '已复制' }).waitFor();
    const text = await page.evaluate(() => window.clip.at(-1));
    await page.locator('.fpa-copy-close').click();
    return text;
  }
  const jsonOf = (text) => JSON.parse(text.trimEnd().split('\n').at(-2));

  browserTest('普通段落写一条意见，复制文本的首行、版本行和 JSON 正确，路径过得了校验', async (open) => {
    const p = makePage();
    const page = await open(p.url);
    await addNote(page, '改成四个月', '三个月内');
    assert.deepEqual(await highlighted(page, 'fpa-note'), ['三个月内']);
    assert.equal(await page.locator('.fpa-toggle').textContent(), '意见 1 · 1 条未复制');
    await openDrawer(page);
    const text = await copy(page);
    const lines = text.split('\n');
    assert.equal(lines[0], '请用 review-page 处理：先把下面全文原样追加到 `garden.review-notes.md`（不存在则新建），再逐条处理这些意见。');
    assert.match(lines[5], /^版本：页面第 1 版 · .+　原文：方案 第 1 版 · .+（plan\.md）$/);
    assert.ok(lines.includes('## 1. plan.md#一、目标 › 目标'));
    const json = jsonOf(text);
    assert.equal(json.tool, 'figure-page');
    assert.deepEqual(json.version, { page: 1, docs: [{ label: '方案', path: 'plan.md', rev: 1 }] });
    const { id, before: b, after: a, ...rest } = json.notes[0];
    assert.match(id, /^[0-9a-f]{16}$/);
    assert.ok(b.endsWith('目标 ') && a.startsWith('种出够'), b + '|' + a);
    assert.deepEqual(rest, { n: 1, heading: '目标', anchor: 'goal', src: 'plan.md#一、目标', quote: '三个月内',
      comment: '改成四个月', inFigure: false });
    const target = script('check-notes-path.py', ['--stdin'], p.repo, /`([^`]+)`/.exec(lines[0])[1]).trim();
    assert.equal(target, p.notes);
    if (process.env.REVIEW_PAGE_SHOW_SAMPLE) console.log(text);
    // 复制过的不再算进「复制意见」，「复制全部」仍然有。
    assert.ok(await page.locator('.fpa-copy').isDisabled());
    assert.equal(jsonOf(await copy(page, '.fpa-copy-all')).notes.length, 1);
  });

  browserTest('选区跨粗体、跨段落', async (open) => {
    const page = await open(makePage().url);
    await addNote(page, '跨粗体', '两个人', '生菜');
    assert.deepEqual(await highlighted(page, 'fpa-note'), ['两个人吃的', '叶菜', '，先从生菜']);
    await addNote(page, '跨段落', '叶菜', '浇水安排');
    await openDrawer(page);
    assert.deepEqual(await page.locator('.fpa-staged .fpa-quote').allTextContents(), ['两个人吃的叶菜，先从生菜', '叶菜，先从生菜和小白菜开始。\n浇水安排']);
    // 高亮不改正文结构。
    assert.equal(await page.evaluate(() => document.querySelector('#goal p').childNodes.length), 3);
  });

  browserTest('鼠标真实拖选也会出现「写意见」；Esc 取消后选区还在', async (open) => {
    const page = await open(makePage().url);
    const box = await page.locator('#goal p').boundingBox();
    await page.mouse.move(box.x + 2, box.y + 12);
    await page.mouse.down();
    await page.mouse.move(box.x + 120, box.y + 12, { steps: 5 });
    await page.mouse.up();
    await page.locator('.fpa-annotate').click();
    await page.keyboard.press('Escape');
    assert.ok(await page.locator('.fpa-annotate').isVisible());
    assert.ok((await page.evaluate(() => String(getSelection()))).length > 3);
    // 空意见不保存。
    await page.locator('.fpa-annotate').click();
    await page.locator('.fpa-save').click();
    assert.equal(await page.locator('.fpa-error').textContent(), '意见不能为空');
  });

  browserTest('展开的折叠区里能划选；定位收起的折叠区会先展开', async (open) => {
    const page = await open(makePage().url);
    await addNote(page, '几次够', '加浇一次');
    await page.evaluate(() => { document.querySelector('details.closed').open = true; });
    await addNote(page, '改成周六', '每周日看一遍');
    await page.evaluate(() => { document.querySelector('details.closed').open = false; scrollTo(0, 0); });
    await openDrawer(page);
    await page.locator('.fpa-staged .fpa-jump').nth(1).click();
    assert.ok(await page.evaluate(() => document.querySelector('details.closed').open));
    const top = (await page.locator('details.closed p').boundingBox()).y;
    assert.ok(top > 0 && top < 800, String(top));
    assert.deepEqual(await highlighted(page, 'fpa-flash'), ['每周日看一遍']);
  });

  browserTest('SVG 里的文字不高亮，意见照样保存', async (open) => {
    const page = await open(makePage().url);
    await addNote(page, '换个词', '水桶滴灌');
    assert.deepEqual(await highlighted(page, 'fpa-note'), []);
    await openDrawer(page);
    assert.deepEqual(await page.locator('.fpa-staged .fpa-badge').allTextContents(), ['未在正文高亮']);
    await page.locator('.fpa-staged .fpa-jump').click();
    assert.equal(jsonOf(await copy(page)).notes[0].inFigure, true);
  });

  browserTest('不接受批注的地方不出现按钮', async (open) => {
    const page = await open(makePage().url);
    for (const text of ['这一段不接受', '页面第 1 版', '修改日志']) {
      await select(page, text);
      await page.waitForTimeout(50);
      assert.ok(await page.locator('.fpa-annotate').isHidden(), text);
    }
    await select(page, '目标', '三个月内');   // 从 <main> 之外的目录拖进正文
    await page.waitForTimeout(50);
    assert.ok(await page.locator('.fpa-annotate').isHidden());
    await select(page, '每周的检查', '这一段不接受');   // 带到不接受批注的段落时只留正文部分
    await page.locator('.fpa-annotate').waitFor();
  });

  browserTest('刷新后未复制的意见还在；编辑、删除、清空', async (open) => {
    const page = await open(makePage().url);
    await addNote(page, '一', '三个月内');
    await addNote(page, '二', '早晚各浇一次');
    await page.reload();
    assert.deepEqual(await highlighted(page, 'fpa-note'), ['三个月内', '早晚各浇一次']);
    assert.ok((await page.evaluate(() => Object.keys(localStorage)))[0].startsWith('figure-page:/'));
    await openDrawer(page);
    await page.locator('.fpa-edit').first().click();
    await page.locator('.fpa-note-text').fill('一改');
    await page.locator('.fpa-save').click();
    assert.equal(await page.locator('.fpa-staged .fpa-comment').first().textContent(), '一改');
    await page.locator('.fpa-delete').first().click();
    assert.equal(await page.locator('.fpa-staged').count(), 1);
    await page.locator('.fpa-clear').click();
    assert.equal(await page.locator('.fpa-staged').count(), 1);
    await page.locator('.fpa-clear').click();
    assert.equal(await page.locator('.fpa-staged').count(), 0);
    assert.deepEqual(await highlighted(page, 'fpa-note'), []);
  });

  browserTest('粘回、记处置、重出页面：意见只读显示并带处置，原文改了标对不上', async (open) => {
    const p = makePage();
    const page = await open(p.url);
    await addNote(page, '改成四个月', '三个月内');
    await addNote(page, '改成一次', '早晚各浇一次');
    await openDrawer(page);
    const text = await copy(page);
    fs.appendFileSync(p.notes, text);
    const id = jsonOf(text).notes[0].id;
    script('record-disposition.py', ['--stdin'], p.repo, 'garden.review-notes.md\n' +
      JSON.stringify({ page: 'garden.html', dispositions: [{ id, action: '采纳', detail: '已改' }] }));
    fs.writeFileSync(p.file, fs.readFileSync(p.file, 'utf-8').replace('三个月内', '四个月内'));
    script('stamp-page.py', [p.file], p.repo);
    await page.reload();
    assert.equal(await page.locator('.fpa-toggle').textContent(), '意见 2');
    assert.deepEqual(await highlighted(page, 'fpa-saved'), ['早晚各浇一次']);
    await openDrawer(page);
    await page.locator('.fpa-group > summary').click();
    assert.equal(await page.locator('.fpa-staged').count(), 0);
    assert.deepEqual(await page.locator('.fpa-saved .fpa-disposition').allTextContents(), ['处置：采纳：已改', '处置：未记录处置']);
    assert.deepEqual(await page.locator('.fpa-saved .fpa-badge').allTextContents(), ['原文已对不上']);
    assert.equal(await page.locator('.fpa-saved .fpa-edit').count(), 0);
  });

  browserTest('剪贴板被拒、存储写不进都有提示', async (open) => {
    const init = () => { Storage.prototype.setItem = () => { throw new Error('full'); }; };
    const page = await open(makePage().url, { clipboard: 'reject', init });
    assert.match(await page.locator('.fpa-notice').textContent(), /刷新后会丢/);
    await addNote(page, '一', '三个月内');
    await openDrawer(page);
    await page.locator('.fpa-copy').click();
    await page.locator('.fpa-copy-status', { hasText: '自动复制失败' }).waitFor();
    assert.match(await page.locator('.fpa-copy-text').inputValue(), /^请用 review-page 处理/);
    await page.getByRole('button', { name: '标记为已复制' }).click();
    assert.equal(await page.locator('.fpa-notice').count(), 1);
  });

  browserTest('Clipboard API 被拒时退到 execCommand', async (open) => {
    const page = await open(makePage().url, { clipboard: 'legacy' });
    await addNote(page, '一', '三个月内');
    await openDrawer(page);
    await page.evaluate(() => document.addEventListener('copy', () => { window.copied = true; }));
    await page.locator('.fpa-copy').click();
    await page.locator('.fpa-copy-status', { hasText: '已复制 1 条' }).waitFor();
    assert.ok(await page.evaluate(() => window.copied));
  });

  browserTest('注入前后正文布局不变；页面样式和批注界面互不影响', async (open) => {
    const rects = (page) => page.evaluate(() => [...document.querySelectorAll('nav, main, main *')]
      .filter((el) => !el.closest('[data-fp-version]')).map((el) => {
        const r = el.getBoundingClientRect();
        return [el.tagName, r.left, r.top, r.width, r.height].join(' ');
      }));
    // 填充点里的文字长短不同会换行，这里去掉它，只比注入段本身的影响。
    const noFill = (html) => html.replace(' data-fp-version', '');
    for (const width of [1280, 390]) {
      const plain = await open(makePage(null, noFill).url, { width });
      const page = await open(makePage(['--annotate'], noFill).url, { width });
      const expected = await rects(plain);
      assert.deepEqual(await rects(page), expected);
      await addNote(page, '一', '早晚各浇');
      await openDrawer(page);
      await page.evaluate(() => scrollTo(0, 0));
      assert.deepEqual(await rects(page), expected);
      assert.equal(await page.locator('.fpa-copy').evaluate((el) => getComputedStyle(el).fontSize), '13px');
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
  });

  browserTest('抽屉不遮左侧目录，打开时目录仍可点', async (open) => {
    const page = await open(makePage().url);
    await openDrawer(page);
    await page.locator('nav a').nth(2).click();
    assert.match(page.url(), /#check$/);
  });

  browserTest('390 宽：按钮和抽屉可用，定位后抽屉让开', async (open) => {
    const page = await open(makePage().url, { width: 390 });
    await addNote(page, '一', '三个月内');
    await openDrawer(page);
    const box = await page.locator('.fpa-drawer').boundingBox();
    assert.ok(box.x >= 0 && box.x + box.width <= 390 && box.height <= 800 * 0.7 + 1, JSON.stringify(box));
    for (const name of ['.fpa-copy', '.fpa-copy-all', '.fpa-clear', '.fpa-drawer-close', '.fpa-jump']) {
      await page.locator(name).click({ trial: true });
    }
    await page.locator('.fpa-drawer-close').click();
    assert.ok(await page.locator('.fpa-drawer').isHidden());
    await openDrawer(page);
    await copy(page);
  });

  browserTest('在意见框里打字，页面自己的快捷键不触发', async (open) => {
    const page = await open(makePage(['--annotate'], (html) => html.replace('</body>',
      '<script>document.addEventListener("keydown", () => { window.pageKeys = (window.pageKeys || 0) + 1; });</script></body>')).url);
    await addNote(page, '先占个位', '三个月内');
    await openDrawer(page);
    await page.locator('.fpa-edit').click();
    await page.locator('.fpa-note-text').pressSequentially('abc');
    assert.equal(await page.evaluate(() => window.pageKeys), undefined);
  });

  browserTest('版本信息：三种填充、页尾、关掉批注也有', async (open) => {
    const points = '<i data-fp-version="page">x</i><i data-fp-version="docs">x</i><i data-fp-version="">x</i><i data-fp-version="别的">x</i>';
    const page = await open(makePage(['--no-annotate'], (html) => html.replace('<h1>', points + '<h1>')).url);
    const [pageText, docsText, all, other] = await page.locator('i[data-fp-version]').allTextContents();
    assert.match(pageText, /^页面第 1 版 · \d{4}-\d\d-\d\d \d\d:\d\d$/);
    assert.match(docsText, /^原文：方案 第 1 版 · \d{4}-\d\d-\d\d \d\d:\d\d（plan\.md）$/);
    assert.equal(all, pageText + '　' + docsText);
    assert.equal(other, all);
    assert.equal(await page.locator('.fpa-version-line').textContent(), all);
    assert.equal(await page.locator('#fpa-host').count(), 0);
    assert.equal(await page.locator('.fpa-log').getAttribute('open'), null);
    // 左侧有固定目录时，页尾跟正文左边对齐，不被目录盖住。
    const edge = await page.evaluate(() => ['main', '#fpa-version'].map((s) => document.querySelector(s).getBoundingClientRect().left));
    assert.equal(edge[0], edge[1]);
  });

  browserTest('body 是网格或弹性盒时，页尾不挤占正文的列', async (open) => {
    for (const rule of ['display:grid;grid-template-columns:200px minmax(0,1fr)', 'display:flex']) {
      const edit = (html) => html.replace('</style>', 'body{' + rule + '} nav{position:sticky;flex:none} main{margin-left:0}</style>');
      const width = async (url) => (await (await open(url)).locator('main').boundingBox()).width;
      assert.equal(await width(makePage([], edit).url), await width(makePage(null, edit).url), rule);
    }
  });

  // ── 模板的目录 ──
  // 用 new-page.py 起一页，把 body 写进 <main>。
  function makeTemplatePage(body) {
    const file = path.join(tmp, 'template' + (count += 1) + '.html');
    script('new-page.py', [file, '--title', '目录'], tmp);
    fs.writeFileSync(file, fs.readFileSync(file, 'utf-8').replace('</main>', () => body + '\n</main>'));
    return pathToFileURL(file).href;
  }
  const tall = '<p style="height:700px">正文</p>';
  const LONG = '这是一个很长的小标题，'.repeat(8) + 'and_a_very_long_identifier_without_any_break_points';
  const OUTLINE = '<header class="hero"><h1>总览</h1><figure><figcaption>图一</figcaption><h3>图里的栏</h3></figure>' + tall + '</header>' +
    '<section id="a"><h2>第一节</h2><figure id="fig"><figcaption>图二</figcaption><div><h3>图里的栏</h3></div></figure>' +
    '<h3 id="direct">直接写的<small>副题</small></h3>' + tall +
    '<div class="item"><h3><span class="tag">标签</span> 包在 <code>div</code> 里的</h3></div>' + tall +
    '<div class="columns"><div><h3>栏名</h3></div><div><h3>栏名</h3></div></div><h4>四级标题</h4>' +
    '<details id="outer"><summary>外层</summary><details id="inner"><summary>内层</summary>' + tall + '<h3 id="folded">折叠区里的</h3><p>细节</p></details></details></section>' +
    '<section id="b"><h2>第二节</h2>' + Array.from({ length: 16 }, (_, i) => '<h3 id="s' + i + '" style="overflow-wrap:anywhere">' + (i === 3 ? LONG : '小节 ' + i) + '</h3><p>一句。</p>').join('') + '</section>' +
    '<section id="c"><h2>没有小节的一节</h2>' + tall + '</section>';
  const outline = (page, root) => page.evaluate((selector) => [...document.querySelectorAll(selector + ' .toc-list > li')].map((li) =>
    [li.querySelector('.toc-title').textContent, [...li.querySelectorAll('.toc-subs .toc-title')].map((el) => el.textContent)]), root);
  const current = (page, root) => page.evaluate((selector) =>
    [...document.querySelectorAll(selector + ' a[aria-current]')].map((a) => a.getAttribute('href')), root);
  const waitCurrent = (page, root, hrefs) => page.waitForFunction(([selector, expected]) =>
    [...document.querySelectorAll(selector + ' a[aria-current]')].map((a) => a.getAttribute('href')).join() === expected, [root, hrefs.join()]);
  // 平滑滚动停下来以后，目标的顶边在屏幕里的位置。
  const settledTop = (page, selector) => page.evaluate(async (s) => {
    let last = NaN, same = 0;
    while (same < 10) {
      await new Promise(requestAnimationFrame);
      same = scrollY === last ? same + 1 : 0;
      last = scrollY;
    }
    return document.querySelector(s).getBoundingClientRect().top;
  }, selector);

  browserTest('目录：二级是节里的内容小标题，图题、图里和并排小栏里的 h3 不收', async (open) => {
    const page = await open(makeTemplatePage(OUTLINE), { width: 1440 });
    const expected = [['总览', []], ['第一节', ['直接写的', '包在 div 里的', '折叠区里的']],
      ['第二节', Array.from({ length: 16 }, (_, i) => (i === 3 ? LONG : '小节 ' + i))], ['没有小节的一节', []]];
    assert.deepEqual(await outline(page, '.toc'), expected);
    assert.deepEqual(await outline(page, '.topbar'), expected);
  });

  browserTest('目录：点收起的折叠区里的小标题，逐层展开并跳到', async (open) => {
    const url = makeTemplatePage(OUTLINE);
    for (const [width, root] of [[1440, '.toc'], [390, '.topbar']]) {
      const page = await open(url, { width });
      await page.evaluate(() => document.querySelector('#direct').scrollIntoView({ behavior: 'instant' }));
      await waitCurrent(page, root, ['#a', '#direct']);
      if (root === '.topbar') await page.locator('.topbar summary').click();
      await page.locator(root + ' a[href="#folded"]').click();
      assert.deepEqual(await page.evaluate(() => ['outer', 'inner'].map((id) => document.getElementById(id).open)), [true, true]);
      const top = await settledTop(page, '#folded');
      assert.ok(top >= 0 && top < 100, width + ': ' + top);
      assert.deepEqual(await current(page, root), ['#a', '#folded']);
      if (root === '.topbar') assert.equal(await page.evaluate(() => document.querySelector('.topbar details').open), false);
    }
  });

  browserTest('目录：滚动时高亮当前节和当前小节，收起的小节不算', async (open) => {
    const page = await open(makeTemplatePage(OUTLINE), { width: 1440 });
    await waitCurrent(page, '.toc', ['#section-1']);
    await page.evaluate(() => document.querySelector('.item h3').scrollIntoView({ behavior: 'instant' }));
    await waitCurrent(page, '.toc', ['#a', '#heading-1']);
    // 折叠区的标题已经越过去了，里面的小节没展开，不能算当前。
    await page.evaluate(() => document.querySelector('#outer').scrollIntoView({ behavior: 'instant' }));
    await page.waitForTimeout(100);
    assert.deepEqual(await current(page, '.toc'), ['#a', '#heading-1']);
    await page.evaluate(() => scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' }));
    await waitCurrent(page, '.toc', ['#c']);
  });

  browserTest('目录：很短的小节点了就高亮它，自己滚动后再按位置算', async (open) => {
    const page = await open(makeTemplatePage(OUTLINE), { width: 1440 });
    await page.locator('.toc a[href="#b"]').click();
    for (const id of ['s5', 's15']) {
      await page.locator('.toc a[href="#' + id + '"]').click();
      const top = await settledTop(page, '#' + id);
      assert.ok(top >= 0 && top < 800, id + ': ' + top);
      assert.deepEqual(await current(page, '.toc'), ['#b', '#' + id]);
    }
    await page.mouse.move(800, 400);
    await page.mouse.wheel(0, -20000);
    await waitCurrent(page, '.toc', ['#section-1']);
  });

  browserTest('目录：小节多、标题长时不撑宽，长标题最多两行，高亮项看得见', async (open) => {
    const url = makeTemplatePage(OUTLINE);
    for (const [width, root] of [[1440, '.toc'], [390, '.topbar nav']]) {
      const page = await open(url, { width });
      await page.evaluate(() => document.querySelector('#s12').scrollIntoView({ behavior: 'instant' }));
      await page.waitForFunction(() => document.querySelector('.toc a[href="#b"]').hasAttribute('aria-current'));
      if (width === 390) await page.locator('.topbar summary').click();
      await page.waitForTimeout(100);
      const box = await page.evaluate((selector) => {
        const scroller = document.querySelector(selector);
        const long = scroller.querySelector('a[href="#s3"]');
        const outer = scroller.getBoundingClientRect();
        const active = [...scroller.querySelectorAll('a[aria-current]')].pop().getBoundingClientRect();
        const title = long.querySelector('.toc-title');
        return { fits: scroller.scrollWidth <= scroller.clientWidth, page: document.documentElement.scrollWidth <= innerWidth,
          lines: Math.round(title.getBoundingClientRect().height / parseFloat(getComputedStyle(title).lineHeight)),
          full: long.title, visible: active.top >= outer.top && active.bottom <= outer.bottom };
      }, root);
      assert.deepEqual(box, { fits: true, page: true, lines: 2, full: LONG, visible: true }, String(width));
    }
  });

  browserTest('样例页：目录是内容提纲，1440 和 390 宽都不横向溢出', async (open) => {
    const url = pathToFileURL(path.join(SKILL, 'assets', 'sample.html')).href;
    for (const [width, root, hidden] of [[1440, '.toc', '.topbar'], [390, '.topbar', '.toc']]) {
      const page = await open(url, { width });
      assert.ok(await page.locator(root).isVisible());
      assert.ok(await page.locator(hidden).isHidden());
      assert.deepEqual(await outline(page, root), [['三号楼图书角', []], ['做书架', []], ['编号上架', []],
        ['借和还', ['超期了怎么提醒', '书弄丢了怎么赔', '登记本每一栏怎么填', '登记本写满以后']]]);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
  });

  browserTest('打印时批注界面隐藏，版本信息保留', async (open) => {
    const page = await open(makePage().url);
    await page.emulateMedia({ media: 'print' });
    assert.ok(await page.locator('.fpa-toggle').isHidden());
    assert.ok(await page.locator('.fpa-version-line').isVisible());
  });

  // 登记过的样例页，加了比纸宽的图和折叠区里的折叠区。
  function makeReport() {
    const file = path.join(tmp, 'report' + (count += 1) + '.html');
    const wide = '<figure><div class="scroll"><svg id="wide-svg" width="1600" height="200" viewBox="0 0 1600 200"></svg></div>' +
      '<div class="scroll"><div id="wide-box" style="min-width:1500px">宽图</div></div></figure>' +
      '<details id="outer"><summary>外</summary><details id="inner"><summary>里</summary><p>最里面</p></details></details>';
    const html = fs.readFileSync(path.join(SKILL, 'assets', 'sample.html'), 'utf-8');
    fs.writeFileSync(file, html.replace('</main>', () => '<section><h2>宽图</h2>' + wide + '</section></main>'));
    script('stamp-page.py', [file], tmp);
    return pathToFileURL(file).href;
  }

  browserTest('导出 PDF：打印时折叠区全部展开，打印完恢复原样', async (open) => {
    const url = makeReport();
    for (const [width, root] of [[1440, '.toc'], [390, '.topbar']]) {
      const page = await open(url, { width, init: () => {
        window.printed = [];
        const states = () => [...document.querySelectorAll('main details:not(.fpa-log)')].map((el) => el.open);
        window.states = states;
        window.print = () => {
          dispatchEvent(new Event('beforeprint'));
          window.printed.push(states());
          dispatchEvent(new Event('afterprint'));
        };
      } });
      await page.evaluate(() => { document.querySelector('#outer').open = true; });
      const before = await page.evaluate(() => window.states());
      assert.ok(before.includes(true) && before.includes(false));
      await page.locator(root + ' .export-pdf').click();
      const printed = await page.evaluate(() => window.printed);
      assert.equal(printed.length, 1);
      assert.ok(printed[0].every(Boolean));
      assert.deepEqual(await page.evaluate(() => window.states()), before);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), String(width));
    }
  });

  browserTest('打印版式：图不超出纸宽，只印正文和版本', async (open) => {
    // A4 竖版去掉两边各 12 毫米，是 703 像素。
    const page = await open(makeReport(), { width: 703 });
    await page.emulateMedia({ media: 'print' });
    for (const hidden of ['.toc', '.topbar', '.fpa-log', '.fpa-toggle']) {
      assert.ok(await page.locator(hidden).first().isHidden(), hidden);
    }
    assert.ok(await page.locator('.fpa-version-line').isVisible());
    const over = await page.evaluate(() => [...document.querySelectorAll('main *')]
      .filter((el) => el.checkVisibility() && el.getBoundingClientRect().right > innerWidth + 1)
      .map((el) => el.id || el.className || el.tagName));
    assert.deepEqual(over, []);
  });

  // Safari 打印时按屏幕宽度判断 min-width，左侧目录的两列布局不能留到纸上。
  browserTest('打印版式：宽窗口里打印，正文也占满纸宽', async (open) => {
    const page = await open(makeReport(), { width: 1440 });
    await page.emulateMedia({ media: 'print' });
    const width = await page.evaluate(() => document.querySelector('main').getBoundingClientRect().width);
    assert.ok(width > 1400, String(width));
  });

  browserTest('导出 PDF：登记时生成过就打开那一份，不走打印', async (open) => {
    const file = path.join(tmp, '报告 #1.html');
    fs.copyFileSync(path.join(SKILL, 'assets', 'sample.html'), file);
    script('stamp-page.py', [file], tmp);
    const html = fs.readFileSync(file, 'utf-8');
    fs.writeFileSync(file, html.replace('"tool":"figure-page"', () => '"tool":"figure-page","pdf":"报告 #1.pdf"'));
    const page = await open(pathToFileURL(file).href, { width: 1440, init: () => {
      window.calls = [];
      window.print = () => window.calls.push('print');
      window.open = (url) => window.calls.push(new URL(url, location.href).href);
    } });
    await page.locator('.toc .export-pdf').click();
    assert.deepEqual(await page.evaluate(() => window.calls), [pathToFileURL(path.join(tmp, '报告 #1.pdf')).href]);
  });
});
