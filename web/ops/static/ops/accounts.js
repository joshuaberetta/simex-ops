// The account menu's other logins (ops/accounts.py): switching to one, or adding one, takes this
// device's push subscriptions along (moved to the login switched to, or dropped), so their
// endpoints go with the form. mail_offline.js wipes the device's offline copies first.
// Signing out sends them too (every app's: Mail's and Messenger's are separate subscriptions), and
// the server drops them (views_inbox.SignOut), so a device alerts for nobody once signed out,
// whichever app the sign-out was in and however slow the connection.
(function () {
  "use strict";
  const forms = document.querySelectorAll('form[data-switch], form[action="/logout/"]');
  if (!forms.length || !("serviceWorker" in navigator) || !navigator.serviceWorker.getRegistrations) return;
  navigator.serviceWorker.getRegistrations()
    .then((regs) => Promise.all(regs.map((r) => (r.pushManager ? r.pushManager.getSubscription().catch(() => null) : null))))
    .then((subs) => {
      for (const s of subs) {
        if (!s) continue;
        for (const f of forms) {
          const i = document.createElement("input");
          i.type = "hidden"; i.name = "endpoint"; i.value = s.endpoint;
          f.appendChild(i);
        }
      }
    })
    .catch(() => {});
})();
