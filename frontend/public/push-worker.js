/* This worker only handles notifications. Dashboard data is never cached. */
self.addEventListener("push", event => {
  let alert = { title: "FISHUT alert", body: "Open the dashboard for details.", path: "/" };
  try { if (event.data) alert = { ...alert, ...event.data.json() }; } catch { /* use fallback text */ }
  event.waitUntil(self.registration.showNotification(alert.title, {
    body: alert.body, tag: alert.tag, icon: "/icon-192.png", data: { path: alert.path },
  }));
});

self.addEventListener("notificationclick", event => {
  event.notification.close();
  const target = new URL(event.notification.data?.path || "/", self.location.origin);
  if (target.origin !== self.location.origin) return;
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(async clients => {
    const client = clients.find(item => new URL(item.url).origin === target.origin);
    if (client) { await client.navigate(target.href); return client.focus(); }
    return self.clients.openWindow(target.href);
  }));
});
