'use strict';
/* Interface languages, shared by the console UI, the upload page and the phone gamepad.
 *
 * The code is written in English; web/i18n/<language>.json maps each English text to Galician and
 * Spanish. The console's servers serve this file at /i18n.js with two lines in front of it:
 *   const I18N_LANG = 'gl';               the language chosen in Settings › Language
 *   const I18N_STRINGS = { ... };         that language's dictionary
 * so a page loaded here, without them, simply shows the English texts.
 */
const LANGS = { gl: 'Galego', es: 'Español', en: 'English' };
const LANG = typeof I18N_LANG === 'string' && I18N_LANG in LANGS ? I18N_LANG : 'en';
const STRINGS = typeof I18N_STRINGS === 'object' ? I18N_STRINGS : {};
const LOCALE = { gl: 'gl-ES', es: 'es-ES', en: 'en-GB' }[LANG];
document.documentElement.lang = LANG;

// t('Connected to {network}', { network }): the text in the chosen language, with its {placeholders} filled
function t(text, vars) {
  const out = STRINGS[text] ?? text;
  return vars ? out.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m)) : out;
}

// tn(3, '{n} game', '{n} games'): singular or plural, with {n}
const tn = (n, one, many, vars) => t(n === 1 ? one : many, { n, ...vars });

// Static page text: <b data-t>Enter the PIN</b> shows the translation of its English content
function translatePage(root = document) {
  root.querySelectorAll('[data-t]').forEach((el) => { el.innerHTML = t(el.innerHTML.trim()); });
  root.querySelectorAll('[data-t-label]').forEach((el) => el.setAttribute('aria-label', t(el.getAttribute('aria-label'))));
}
