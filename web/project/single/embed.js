// Loader of the single-file review (kipr/project/single.py): the viewer's scripts and every file it reads are
// in this page, zstd-packed as base64 in inert <script type="application/zstd"> blocks, so it needs no server,
// no neighboring files and no network. Runs after fzstd.js, in the same inline script.
//
//   window.KIPR_EMBED = {has(path), bytes(path) -> Uint8Array, text(path), run(path)}
//
// js/util.js and pcba3d/assets.js ask it before anything else. The files of one block (a file's base and head,
// which are nearly the same) are unpacked together, on first use; the last few blocks are kept.
// The page's CSP allows exactly the inline scripts whose hashes it lists: run() can only start those.
(function () {
  'use strict';
  var KEEP = 4;
  var index = JSON.parse(document.getElementById('kipr-index').textContent); // {files: {path: [block, at, size]}}
  var kept = new Map();

  function block(n) {
    var data = kept.get(n);
    if (data) kept.delete(n);
    else {
      var bin = atob(document.getElementById('kipr-block-' + n).textContent);
      var packed = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) packed[i] = bin.charCodeAt(i);
      data = window.fzstd.decompress(packed);
    }
    kept.set(n, data);
    if (kept.size > KEEP) kept.delete(kept.keys().next().value);
    return data;
  }

  function has(path) { return Object.prototype.hasOwnProperty.call(index.files, path); }

  function bytes(path) {
    if (!has(path)) throw new Error(path + ' is not in this file');
    var f = index.files[path];
    return block(f[0]).slice(f[1], f[1] + f[2]);
  }

  function text(path) { return new TextDecoder().decode(bytes(path)); }

  function run(path) {
    var s = document.createElement('script');
    s.textContent = text(path);
    document.head.appendChild(s);
  }

  window.KIPR_EMBED = { has: has, bytes: bytes, text: text, run: run };
  window.KIPR_DATA = { review: JSON.parse(text('project-review.json')), pcba3d: has('pcba3d/pcba3d.bundle.js') };
  run('js/bundle.js');
}());
