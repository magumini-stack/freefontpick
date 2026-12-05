/* 편집기 틀의 왼쪽 도구 줄 — GIF 만들기·텍스트 디자인 공통 (2026-12-05).
   도구 단추(data-pane)를 누르면 #ed 의 data-pane 만 바꾼다. 무엇을 보일지는 페이지 CSS 가 정한다.
   페이지별로 할 일은 ed 의 'ed:pane' 알림을 듣고 한다. */
(function () {
  var ed = document.getElementById('ed');
  if (!ed) return;
  var rail = ed.querySelector('.ed-rail');

  function mark(pane) {
    ed.setAttribute('data-pane', pane);
    Array.prototype.forEach.call(rail.querySelectorAll('button[data-pane]'), function (b) {
      b.setAttribute('aria-pressed', String(b.getAttribute('data-pane') === pane));
    });
  }

  function select(pane) {
    var changed = ed.getAttribute('data-pane') !== pane;
    mark(pane);
    if (changed) Array.prototype.forEach.call(ed.querySelectorAll('.ed-side, .ed-side > *'), function (el) { el.scrollTop = 0; });
    ed.dispatchEvent(new CustomEvent('ed:pane', {detail: pane}));
  }

  rail.addEventListener('click', function (e) {
    var b = e.target.closest('button');
    if (!b) return;
    if (b.classList.contains('ed-ai')) {            // AI 추천폰트 — 챗봇의 (감춰 둔) 단추를 대신 누른다
      var c = document.querySelector('.ffc-btn');
      if (c) c.click();
      return;
    }
    select(b.getAttribute('data-pane'));
  });

  mark(ed.getAttribute('data-pane'));
  window.ffpEd = {el: ed, mark: mark, select: select, pane: function () { return ed.getAttribute('data-pane'); }};
})();
