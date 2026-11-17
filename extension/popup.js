// このブラウザの KULMS の Cookie（ログインしたセッション）を読み、学習管理アプリの /api/kulms/cookies に送る。
// Cookie は KULMS のものだけを読み、指定した学習管理アプリ以外には送らない。
'use strict';
const KULMS = 'https://lms.gakusei.kyoto-u.ac.jp';
const DEFAULT_APP = 'http://localhost:4173';
const $ = (s) => document.querySelector(s);
const say = (t) => { $('#status').textContent = t; };

// Firefox で First-Party Isolation を有効にしていても KULMS の Cookie を読めるようにする（Chrome はこの指定を受け付けない）
async function kulmsCookies() {
  try {
    return await chrome.cookies.getAll({ url: KULMS + '/portal', firstPartyDomain: null });
  } catch {
    return await chrome.cookies.getAll({ url: KULMS + '/portal' });
  }
}

chrome.storage.local.get('app').then(({ app }) => { $('#app').value = app || DEFAULT_APP; });

$('#open').addEventListener('click', () => chrome.tabs.create({ url: KULMS + '/portal/login' }));

$('#send').addEventListener('click', () => {
  let app;
  try {
    app = new URL($('#app').value.trim() || DEFAULT_APP).origin;
  } catch {
    say('学習管理アプリの URL が正しくありません。');
    return;
  }
  // 権限の確認はクリックの直後に行う（ブラウザがユーザー操作の中でしか許可を出さないため）。
  // Firefox は確認画面を出すとこの小窓を閉じるので、許可したらもう一度押してもらう。
  say('権限を確認しています。許可を求められたら許可し、小窓が閉じたらもう一度押してください。');
  chrome.permissions.request({ origins: [KULMS + '/*', app + '/*'] }).then(async (granted) => {
    if (!granted) { say('権限が許可されませんでした。'); return; }
    await chrome.storage.local.set({ app });
    say('送信しています…');
    const cookies = (await kulmsCookies())
      .map((c) => ({ name: c.name, value: c.value, domain: c.domain, path: c.path }));
    if (!cookies.length) { say('KULMS の Cookie がありません。先に KULMS にログインしてください。'); return; }
    try {
      const r = await fetch(app + '/api/kulms/cookies', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ cookies }),
      });
      const j = await r.json();
      say(j.loggedIn ? '送信しました。学習管理アプリの KULMS がログイン済みになりました。' : (j.error || 'ログインを確認できませんでした。'));
    } catch (e) {
      say('学習管理アプリに接続できませんでした（' + app + '）。');
    }
  }, (e) => say('権限を確認できませんでした: ' + e.message));
});
