// 目录、当前节高亮、细节全部展开 / 收起。不跑脚本时正文照常可读，只是没有目录。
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

  // 图题去掉副题，只留编号和题目。
  function captionText(caption) {
    const copy = caption.cloneNode(true);
    copy.querySelectorAll('.subtitle').forEach(function (el) { el.remove(); });
    return copy.textContent.trim();
  }

  // <main> 下面带标题的 <header> 和 <section> 各算一节。
  function readSections() {
    const sections = [];
    Array.from(main.children).forEach(function (el) {
      const heading = el.matches('header, section') && el.querySelector('h1, h2');
      if (!heading) return;
      const number = el.querySelector('.section-head .number');
      const figures = Array.from(el.querySelectorAll('figure')).filter(function (figure) {
        return figure.querySelector('figcaption');
      });
      sections.push({
        el: el,
        id: ensureId(el, 'section-'),
        title: heading.textContent.trim(),
        number: number ? number.textContent.trim() : '',
        figures: figures.map(function (figure) {
          return { el: figure, id: ensureId(figure, 'figure-'), title: captionText(figure.querySelector('figcaption')) };
        }),
      });
    });
    return sections;
  }

  function link(id, number, title) {
    const a = element('a');
    a.href = '#' + id;
    if (number) a.appendChild(element('span', 'toc-number', number));
    a.appendChild(element('span', '', title));
    return a;
  }

  function buildNav(sections) {
    const nav = element('nav');
    nav.setAttribute('aria-label', '目录');
    const list = element('ol', 'toc-list');
    sections.forEach(function (section) {
      const item = element('li');
      item.appendChild(link(section.id, section.number, section.title));
      if (section.figures.length) {
        const figures = element('ol', 'toc-figures');
        section.figures.forEach(function (figure) {
          const row = element('li');
          row.appendChild(link(figure.id, '', figure.title));
          figures.appendChild(row);
        });
        item.appendChild(figures);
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

  const sections = readSections();
  if (!sections.length) return;
  const details = Array.from(main.querySelectorAll('details'));

  // 宽屏的左侧目录和窄屏的顶部条各有一份目录，由样式决定显示哪一份。
  const side = element('aside', 'toc');
  const sideHead = element('div', 'toc-head');
  sideHead.append(element('b', '', '目录'), buildToggle(details));
  side.append(sideHead, buildNav(sections));

  const bar = element('div', 'topbar');
  const menu = element('details');
  const summary = element('summary', '', '目录');
  const barSection = element('span', 'topbar-section');
  summary.appendChild(barSection);
  menu.append(summary, buildNav(sections));
  bar.append(menu, buildToggle(details));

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
  // 读者单独开合某一个时，按钮上的字也要跟着变。
  details.forEach(function (el) { el.addEventListener('toggle', updateButtons); });
  updateButtons();

  // ── 当前节高亮 ──
  let marked = '';
  let waiting = false;

  // 顶边已经越过 y 的最后一个；都没越过就是 null。
  function lastAbove(items, y) {
    let found = null;
    items.forEach(function (item) {
      if (item.el.getBoundingClientRect().top <= y) found = item;
    });
    return found;
  }

  function markCurrent() {
    waiting = false;
    const y = Math.min(window.innerHeight * 0.3, 160);
    let section = lastAbove(sections, y) || sections[0];
    // 最后一节可能很短，顶边到不了 y，滚到底就算到了。
    const page = document.documentElement;
    const canScroll = page.scrollHeight > window.innerHeight;
    if (canScroll && window.scrollY + window.innerHeight >= page.scrollHeight - 2) section = sections[sections.length - 1];
    const figure = lastAbove(section.figures, y);

    const key = section.id + '/' + (figure ? figure.id : '');
    if (key === marked) return;
    marked = key;
    barSection.textContent = (section.number + ' ' + section.title).trim();
    document.querySelectorAll('.toc-list').forEach(function (list) {
      Array.from(list.children).forEach(function (item, index) {
        item.classList.toggle('current', sections[index] === section);
      });
      list.querySelectorAll('a').forEach(function (a) {
        const id = a.getAttribute('href').slice(1);
        if (id === section.id || (figure && id === figure.id)) a.setAttribute('aria-current', 'true');
        else a.removeAttribute('aria-current');
      });
    });
    keepInView(side.querySelector('.current'));
  }

  // 目录可能比屏幕高，保证高亮的那一项看得见。
  function keepInView(item) {
    const height = side.clientHeight;
    if (!height) return;
    const box = item.getBoundingClientRect();
    if (box.top < 60 || box.bottom > height - 20) side.scrollTop += box.top - height * 0.35;
  }

  function requestMark() {
    if (waiting) return;
    waiting = true;
    requestAnimationFrame(markCurrent);
  }
  window.addEventListener('scroll', requestMark, { passive: true });
  window.addEventListener('resize', requestMark);
  markCurrent();

  // 顶部条的目录：选好一项就合上。
  menu.addEventListener('click', function (event) {
    if (event.target.closest('a')) menu.open = false;
  });
})();
