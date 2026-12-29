// review-page 新写的脚本：填 data-fp-version，摆好页尾版本信息。由 stamp-page.py 注入，不管加没加批注都有。
(function () {
  'use strict';

  // 版本文字由 stamp-page.py 拼好，这里只填，不再拼一遍。
  function fillVersionPoints(texts) {
    document.querySelectorAll('[data-fp-version]').forEach(function (el) {
      const kind = el.getAttribute('data-fp-version');
      el.textContent = kind === 'page' ? texts.page : kind === 'docs' ? texts.docs : texts.all;
    });
  }

  // 页尾在 </body> 前的正常文档流里。有两种布局要另外照顾：
  // body 自己是弹性盒或网格：多出来的子元素会挤占正文的列，挪到 <main> 末尾。
  // 左侧有固定目录、正文靠外边距让开：页尾从 body 左边起会被目录盖住，跟正文左边对齐。
  function placeFooter() {
    const footer = document.getElementById('fpa-version');
    const main = document.querySelector('main');
    if (!footer) return;
    if (/flex|grid/.test(getComputedStyle(document.body).display)) {
      (main || document.documentElement).appendChild(footer);
      // 已经在正文的内容区里，不再自带左右内边距，文字才和正文左边对齐。
      footer.style.paddingLeft = '0';
      footer.style.paddingRight = '0';
      return;
    }
    if (!main) return;
    function align() {
      footer.style.marginLeft = '0';
      const gap = main.getBoundingClientRect().left - footer.getBoundingClientRect().left;
      footer.style.marginLeft = Math.max(0, gap) + 'px';
      footer.style.maxWidth = main.getBoundingClientRect().width + 'px';
      // 正文靠内边距缩进时，页尾的文字也缩进同样多。
      const pad = getComputedStyle(main);
      footer.style.paddingLeft = pad.paddingLeft;
      footer.style.paddingRight = pad.paddingRight;
    }
    align();
    window.addEventListener('resize', align);
  }

  function start() {
    try {
      fillVersionPoints(JSON.parse(document.getElementById('fpa-data').textContent).version_text);
    } catch (e) { /* 数据块坏了：填充点保留页面作者写的文字 */ }
    placeFooter();
  }

  // 等页面自己的脚本先跑完，填充点和布局才是最终的样子。
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
