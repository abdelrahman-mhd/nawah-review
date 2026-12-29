/* أدوات الجداول: رأس ثابت + فرز بالنقر + تصفح — بوصلة */
(function () {

  function topOffset() {
    var top = document.querySelector('.top');
    if (top) document.documentElement.style.setProperty('--b-top-h', top.offsetHeight + 'px');
  }

  function cellNum(txt) {
    var t = txt.replace(/\u200f|\u200e/g, '').trim();
    var d = t.match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
    if (d) return parseInt(d[3] + d[2] + d[1], 10);
    if (!/^-?[\d.,\s]+$/.test(t)) return null;
    var n = parseFloat(t.replace(/,/g, ''));
    return isNaN(n) ? null : n;
  }

  function makePager(tbl, rows) {
    var box = document.createElement('div');
    box.className = 'pager no-print';
    box.innerHTML = '<button type="button" class="pg-prev" aria-label="السابق">‹</button>' +
                    '<span class="pg-info" role="status"></span>' +
                    '<button type="button" class="pg-next" aria-label="التالي">›</button>';
    var wrap = tbl.closest('.tw');
    if (wrap) { wrap.appendChild(box); }
    else { tbl.parentNode.insertBefore(box, tbl.nextSibling); }
    return box;
  }

  function setup(tbl) {
    if (tbl.dataset.tt) return;
    tbl.dataset.tt = '1';
    var body = tbl.tBodies[0];
    if (!body || !body.rows.length) return;
    var rows = Array.prototype.slice.call(body.rows);
    var ths = Array.prototype.slice.call(tbl.querySelectorAll('thead th'));
    var PAGE = parseInt(tbl.dataset.pageSize || '25', 10);
    var pager = rows.length > PAGE ? makePager(tbl, rows) : null;
    var page = 0;

    function render() {
      if (!pager) return;
      var pages = Math.ceil(rows.length / PAGE);
      if (page > pages - 1) page = pages - 1;
      if (page < 0) page = 0;
      var from = page * PAGE, to = Math.min(from + PAGE, rows.length);
      rows.forEach(function (r, i) { r.hidden = i < from || i >= to; });
      pager.querySelector('.pg-info').textContent = (from + 1) + '–' + to + ' من ' + rows.length;
      pager.querySelector('.pg-prev').disabled = page === 0;
      pager.querySelector('.pg-next').disabled = page >= pages - 1;
    }

    if (pager) {
      pager.querySelector('.pg-prev').addEventListener('click', function () { page--; render(); });
      pager.querySelector('.pg-next').addEventListener('click', function () { page++; render(); });
      render();
    }

    ths.forEach(function (th, i) {
      var label = th.textContent.trim();
      if (th.classList.contains('no-sort') || !label || label === 'الإجراء') return;
      th.classList.add('sortable');
      th.tabIndex = 0;
      th.setAttribute('role', 'columnheader');
      function sort() {
        var dir = th.dataset.dir === 'asc' ? 'desc' : 'asc';
        ths.forEach(function (o) {
          delete o.dataset.dir; o.classList.remove('asc', 'desc'); o.removeAttribute('aria-sort');
        });
        th.dataset.dir = dir;
        th.classList.add(dir);
        th.setAttribute('aria-sort', dir === 'asc' ? 'ascending' : 'descending');
        rows.sort(function (a, b) {
          var xa = a.cells[i] ? a.cells[i].textContent.trim() : '';
          var xb = b.cells[i] ? b.cells[i].textContent.trim() : '';
          var na = cellNum(xa), nb = cellNum(xb);
          if (na !== null && nb !== null) return dir === 'asc' ? na - nb : nb - na;
          return dir === 'asc' ? xa.localeCompare(xb, 'ar') : xb.localeCompare(xa, 'ar');
        });
        rows.forEach(function (r) { body.appendChild(r); });
        page = 0;
        render();
      }
      th.addEventListener('click', sort);
      th.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); sort(); }
      });
    });
  }

  /* ترتيب كروت الموبايل */
  var MOB_LABELS = { date: 'التاريخ', total: 'الإجمالي', name: 'الاسم', num: 'الرقم' };
  function setupCards(box) {
    if (box.dataset.mt) return;
    box.dataset.mt = '1';
    var cards = [].slice.call(box.querySelectorAll('.mcard'));
    if (cards.length < 2) return;
    var keys = Object.keys(MOB_LABELS).filter(function (k) { return cards[0].dataset['sort' + k.charAt(0).toUpperCase() + k.slice(1)] !== undefined; });
    if (!keys.length) return;
    var bar = document.createElement('div');
    bar.className = 'mob-sort no-print';
    var sel = document.createElement('select');
    sel.setAttribute('aria-label', 'ترتيب الكروت');
    sel.innerHTML = '<option value="">الأحدث أولًا</option>' + keys.map(function (k) {
      return '<option value="' + k + '">' + MOB_LABELS[k] + ' ↑</option>';
    }).join('');
    bar.appendChild(sel);
    box.parentNode.insertBefore(bar, box);
    var original = cards.slice();
    sel.addEventListener('change', function () {
      var k = sel.value, list = k ? cards.slice() : original.slice();
      if (k) {
        var attr = 'sort' + k.charAt(0).toUpperCase() + k.slice(1);
        list.sort(function (a, b) {
          var x = a.dataset[attr] || '', y = b.dataset[attr] || '';
          var nx = cellNum(x), ny = cellNum(y);
          if (nx !== null && ny !== null) return nx - ny;
          return String(x).localeCompare(String(y), 'ar');
        });
      }
      list.forEach(function (c) { box.appendChild(c); });
    });
  }

  function init() {
    topOffset();
    document.querySelectorAll('table.grid').forEach(setup);
    document.querySelectorAll('.mob-cards').forEach(setupCards);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
  window.addEventListener('resize', topOffset);
})();
