'use strict';
// Two interface languages (ru / en). The English text itself is the key: __('Check everything') returns the Russian
// text from the dictionary when the language is Russian, and the same English text otherwise.
// The dictionary comes from the server (/lang.js → window.I18N, file lang/ru.json); the language is chosen in the left
// panel and kept on the server (data/settings.json → lang), because notifications and reports are also made there.
// Changing the language reloads the page, so strings defined once at start (tables, hints) are built again.
(function () {
  const I = window.I18N || { lang: 'en', dict: {} };
  const D = I.dict || {};
  const has = Object.prototype.hasOwnProperty;
  window.LANG = I.lang === 'ru' ? 'ru' : 'en';

  // __('Text {name}', { name: value }) — translate and substitute the parameters
  window.__ = function (key, p) {
    let s = window.LANG === 'ru' && has.call(D, key) ? D[key] : key;
    if (p) s = s.replace(/\{(\w+)\}/g, (m, k) => (k in p ? p[k] : m));
    return s;
  };

  // plural(n, 'hop', 'hops') — a word in the right form; in Russian the three forms live in the dictionary as 'hop|hops'
  window.plural = function (n, one, many) {
    const f = window.LANG === 'ru' ? String(D[one + '|' + many] || '').split('|') : [];
    if (f.length === 3) {
      const a = Math.abs(n) % 10, b = Math.abs(n) % 100;
      return a === 1 && b !== 11 ? f[0] : a >= 2 && a <= 4 && (b < 12 || b > 14) ? f[1] : f[2];
    }
    return n === 1 ? one : many;
  };

  document.documentElement.lang = window.LANG;
  if (window.LANG !== 'ru') return;

  // Static text of index.html: text nodes and a few attributes, looked up in the same dictionary.
  const ATTRS = ['placeholder', 'title', 'aria-label', 'alt'];
  function walk(el) {
    if (el.nodeType === 3) {
      const v = el.nodeValue, core = v.replace(/\s+/g, ' ').trim();
      if (core && has.call(D, core)) el.nodeValue = v.match(/^\s*/)[0] + D[core] + v.match(/\s*$/)[0];
      return;
    }
    if (el.nodeType !== 1 || el.tagName === 'SCRIPT' || el.tagName === 'STYLE') return;
    for (const a of ATTRS) {
      const v = el.getAttribute(a);
      if (v && has.call(D, v)) el.setAttribute(a, D[v]);
    }
    el.childNodes.forEach(walk);
  }
  walk(document.body);
})();
