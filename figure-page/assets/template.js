// 目录、当前节高亮、细节全部展开 / 收起、导出 PDF。不跑脚本时正文照常可读，只是没有目录。
(function () {
  'use strict';

  const main = document.querySelector('main');
  if (!main) return;

  function element(tag, className, text) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text) el.textContent = text;
    return el;
  }

  // 目录要靠 id 跳转。页面作者写了就用他的，没写就补一个不重复的。
  function ensureId(el, prefix) {
    let n = 1;
    while (!el.id) {
      if (!document.getElementById(prefix + n)) el.id = prefix + n;
      n += 1;
    }
    return el.id;
  }

  // 小标题里的 <small> 副题和 .tag 标签不进目录。
  function subheadingText(heading) {
    const copy = heading.cloneNode(true);
    copy.querySelectorAll('small, .tag').forEach(function (el) { el.remove(); });
    return copy.textContent.replace(/\s+/g, ' ').trim();
  }

  // 一节里的内容小标题。图里和并排小栏里的 h3 只是那一格的名字，不算。
  function readSubheadings(section) {
    return Array.from(section.querySelectorAll('h3')).filter(function (heading) {
      return !heading.closest('figure, .columns') && subheadingText(heading);
    }).map(function (heading) {
      return { el: heading, id: ensureId(heading, 'heading-'), title: subheadingText(heading) };
    });
  }

  // <main> 下面带标题的 <header> 和 <section> 各算一节。
  function readSections() {
    const sections = [];
    Array.from(main.children).forEach(function (el) {
      const heading = el.matches('header, section') && el.querySelector('h1, h2');
      if (!heading) return;
      const number = el.querySelector('.section-head .number');
      sections.push({
        el: el,
        id: ensureId(el, 'section-'),
        title: heading.textContent.trim(),
        number: number ? number.textContent.trim() : '',
        subs: readSubheadings(el),
      });
    });
    return sections;
  }

  function link(id, number, title) {
    const a = element('a');
    a.href = '#' + id;
    if (number) a.appendChild(element('span', 'toc-number', number));
    a.appendChild(element('span', 'toc-title', title));
    // 长标题在目录里会截断，悬停时看全文。
    a.title = title;
    return a;
  }

  function buildNav(sections) {
    const nav = element('nav');
    nav.setAttribute('aria-label', '目录');
    const list = element('ol', 'toc-list');
    sections.forEach(function (section) {
      const item = element('li');
      item.appendChild(link(section.id, section.number, section.title));
      if (section.subs.length) {
        const subs = element('ol', 'toc-subs');
        section.subs.forEach(function (sub) {
          const row = element('li');
          row.appendChild(link(sub.id, '', sub.title));
          subs.appendChild(row);
        });
        item.appendChild(subs);
      }
      list.appendChild(item);
    });
    nav.appendChild(list);
    return nav;
  }

  // 页面里没有折叠区就不放按钮。
  function buildToggle(details) {
    const button = element('button', 'toggle-details');
    button.type = 'button';
    button.hidden = details.length === 0;
    return button;
  }

  // 登记脚本在页面旁边生成过 PDF，就打开那一份。文件名在它注入的数据里，没生成时没有这一项。
  function pdfName() {
    try { return JSON.parse(document.getElementById('fpa-data').textContent).pdf; } catch (e) { return null; }
  }

  // 没有生成好的，才打开浏览器的打印窗口，在里面选「存储为 PDF」。版式在样式的 @media print 里。
  function buildExport() {
    const button = element('button', 'export-pdf', '导出 PDF');
    button.type = 'button';
    button.addEventListener('click', function () {
      const name = pdfName();
      if (name) window.open(encodeURIComponent(name), '_blank');
      else window.print();
    });
    return button;
  }

  const details = Array.from(main.querySelectorAll('details'));

  // 纸上点不开折叠区，打印前全部展开，打印完把原来收起的收回去。
  // 从浏览器菜单打印、登记脚本导出时也走这里。
  let unfolded = [];
  window.addEventListener('beforeprint', function () {
    details.forEach(function (el) {
      if (el.open) return;
      el.open = true;
      unfolded.push(el);
    });
  });
  window.addEventListener('afterprint', function () {
    unfolded.forEach(function (el) { el.open = false; });
    unfolded = [];
  });

  const sections = readSections();
  if (!sections.length) return;

  // 宽屏的左侧目录和窄屏的顶部条各有一份目录，由样式决定显示哪一份。
  const side = element('aside', 'toc');
  const sideHead = element('div', 'toc-head');
  sideHead.append(element('b', '', '目录'), buildToggle(details), buildExport());
  side.append(sideHead, buildNav(sections));

  const bar = element('div', 'topbar');
  const menu = element('details');
  const summary = element('summary', '', '目录');
  const barSection = element('span', 'topbar-section');
  summary.appendChild(barSection);
  menu.append(summary, buildNav(sections));
  bar.append(menu, buildToggle(details), buildExport());

  // 目录重复正文的标题，不让批注落在上面。
  [side, bar].forEach(function (el) { el.setAttribute('data-no-annotate', ''); });
  document.body.insertBefore(side, main);
  document.body.insertBefore(bar, main);
  document.body.classList.add('with-toc');

  // ── 全部展开 / 收起 ──
  const buttons = [side, bar].map(function (el) { return el.querySelector('.toggle-details'); });

  function allOpen() {
    return details.every(function (el) { return el.open; });
  }
  function updateButtons() {
    buttons.forEach(function (button) { button.textContent = allOpen() ? '细节全部收起' : '细节全部展开'; });
  }
  buttons.forEach(function (button) {
    button.addEventListener('click', function () {
      const open = !allOpen();
      details.forEach(function (el) { el.open = open; });
      updateButtons();
    });
  });
  // 读者单独开合某一个时，按钮上的字要跟着变，各小节的位置也变了。
  details.forEach(function (el) {
    el.addEventListener('toggle', function () { updateButtons(); requestMark(); });
  });
  updateButtons();

  // ── 当前节高亮 ──
  let marked = '';
  let waiting = false;
  // 刚从目录里点的那一项，读者自己滚动之前都高亮它。
  // 小节很短或者靠近页尾时，按位置会算到别的小节。
  let picked = null;

  // 顶边已经越过 y 的最后一个；都没越过就是 null。收起的折叠区里的不算。
  function lastAbove(items, y) {
    let found = null;
    items.forEach(function (item) {
      if (item.el.checkVisibility() && item.el.getBoundingClientRect().top <= y) found = item;
    });
    return found;
  }

  function markCurrent() {
    waiting = false;
    // 页尾的节和小节可能很短，顶边到不了上面那条线，滚到底就算到了最后一个。
    const page = document.documentElement;
    const canScroll = page.scrollHeight > window.innerHeight;
    const atBottom = canScroll && window.scrollY + window.innerHeight >= page.scrollHeight - 2;
    const y = atBottom ? window.innerHeight : Math.min(window.innerHeight * 0.3, 160);
    const section = picked ? picked.section : lastAbove(sections, y) || sections[0];
    const sub = picked ? picked.sub : lastAbove(section.subs, y);

    const key = section.id + '/' + (sub ? sub.id : '');
    if (key === marked) return;
    marked = key;
    barSection.textContent = (section.number + ' ' + section.title).trim();
    document.querySelectorAll('.toc-list').forEach(function (list) {
      Array.from(list.children).forEach(function (item, index) {
        item.classList.toggle('current', sections[index] === section);
      });
      list.querySelectorAll('a').forEach(function (a) {
        const id = a.getAttribute('href').slice(1);
        if (id === section.id || (sub && id === sub.id)) a.setAttribute('aria-current', 'true');
        else a.removeAttribute('aria-current');
      });
    });
    keepInView(side);
  }

  // 目录可能比屏幕高，保证高亮的那一项看得见。小节和它所在的节都高亮时，看小节。
  function keepInView(scroller) {
    const height = scroller.clientHeight;
    if (!height) return;
    const item = Array.from(scroller.querySelectorAll('a[aria-current]')).pop();
    const box = item.getBoundingClientRect();
    const top = box.top - scroller.getBoundingClientRect().top;
    if (top < 60 || top + box.height > height - 20) scroller.scrollTop += top - height * 0.35;
  }

  function requestMark() {
    if (waiting) return;
    waiting = true;
    requestAnimationFrame(markCurrent);
  }
  window.addEventListener('scroll', requestMark, { passive: true });
  window.addEventListener('resize', requestMark);
  ['wheel', 'touchmove', 'keydown', 'pointerdown'].forEach(function (type) {
    window.addEventListener(type, function () { picked = null; }, { passive: true });
  });
  markCurrent();

  // ── 点目录 ──
  // 目标在收起的折叠区里时先展开，浏览器随后才跳得过去。
  function openFolds(el) {
    for (let fold = el.closest('details'); fold; fold = fold.parentElement.closest('details')) fold.open = true;
  }

  function onPick(event) {
    const a = event.target.closest('.toc-list a');
    if (!a) return;
    const id = a.getAttribute('href').slice(1);
    sections.forEach(function (section) {
      if (section.id === id) picked = { section: section, sub: null };
      section.subs.forEach(function (sub) {
        if (sub.id === id) picked = { section: section, sub: sub };
      });
    });
    openFolds(document.getElementById(id));
    menu.open = false;
    requestMark();
  }
  side.addEventListener('click', onPick);
  bar.addEventListener('click', onPick);
  menu.addEventListener('toggle', function () {
    if (menu.open) keepInView(menu.querySelector('nav'));
  });
})();
