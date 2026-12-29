// このブラウザの KULMS の Cookie（ログインしたセッション）を読み、Study アプリの /api/kulms/cookies に送る。
// Cookie は KULMS のものだけを読み、指定したアプリ以外には送らない。
'use strict';
const KULMS = 'https://lms.gakusei.kyoto-u.ac.jp';
const DEFAULT_APP = 'http://localhost:4173';
const $ = (s) => document.querySelector(s);
const say = (t, tone = '') => {
  const el = $('#status');
  el.textContent = t;
  if (tone) el.dataset.tone = tone;
  else delete el.dataset.tone;
};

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
  const sendBtn = $('#send');
  let app;
  try {
    const parsed = new URL($('#app').value.trim() || DEFAULT_APP);
    if (!['http:', 'https:'].includes(parsed.protocol)) throw new Error('protocol');
    app = parsed.origin;
  } catch {
    say('Study アプリの URL が正しくありません。', 'error');
    return;
  }
  // 権限の確認はクリックの直後に行う（ブラウザがユーザー操作の中でしか許可を出さないため）。
  say('権限を確認しています。許可を求められたら許可し、小窓が閉じたらもう一度押してください。');
  sendBtn.disabled = true;
  chrome.permissions.request({ origins: [KULMS + '/*', app + '/*'] }).then(async (granted) => {
    try {
      if (!granted) {
        say('権限が許可されませんでした。', 'error');
        return;
      }
      await chrome.storage.local.set({ app });
      say('送信しています…');
      const cookies = (await kulmsCookies())
        .map((c) => ({ name: c.name, value: c.value, domain: c.domain, path: c.path }));
      if (!cookies.length) {
        say('KULMS の Cookie がありません。先に KULMS にログインしてください。', 'error');
        return;
      }
      const r = await fetch(app + '/api/kulms/cookies', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ cookies }),
        signal: AbortSignal.timeout(15000),
      });
      const j = await r.json();
      if (j.loggedIn) say('送信しました。Study の KULMS がログイン済みになりました。', 'ok');
      else say(j.error || 'ログインを確認できませんでした。', 'error');
    } catch {
      say('Study アプリに接続または送信準備ができませんでした（' + app + '）。', 'error');
    } finally {
      sendBtn.disabled = false;
    }
  }, (e) => {
    say('権限を確認できませんでした: ' + e.message, 'error');
    sendBtn.disabled = false;
  });
});
