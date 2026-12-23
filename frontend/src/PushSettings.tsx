import { useEffect, useState } from "react";
import { api } from "./api";

type PushConfig = { enabled: boolean; public_key: string };

function publicKey(value: string): ArrayBuffer {
  const padded = value.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - value.length % 4) % 4);
  return Uint8Array.from(atob(padded), char => char.charCodeAt(0)).buffer;
}

export function PushSettings() {
  const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const [config, setConfig] = useState<PushConfig | null>(null);
  const [subscription, setSubscription] = useState<PushSubscription | null>(null);
  const [registered, setRegistered] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!supported) return;
    api<PushConfig>("/notifications/config").then(setConfig).catch(() => setMessage("Notifications are temporarily unavailable."));
    navigator.serviceWorker.getRegistration("/").then(reg => reg?.pushManager.getSubscription()).then(sub => {
      if (sub) setSubscription(sub);
    }).catch(() => setMessage("Browser notification settings are unavailable."));
  }, [supported]);

  async function enable() {
    if (!config?.enabled) return;
    setBusy(true);
    setMessage("");
    try {
      if (await Notification.requestPermission() !== "granted") throw new Error("Allow notifications in your browser settings.");
      await navigator.serviceWorker.register("/push-worker.js");
      const registration = await navigator.serviceWorker.ready;
      const sub = await registration.pushManager.getSubscription() ?? await registration.pushManager.subscribe({
        userVisibleOnly: true, applicationServerKey: publicKey(config.public_key),
      });
      await api("/notifications/subscribe", { method: "POST", body: JSON.stringify(sub.toJSON()) });
      setSubscription(sub);
      setRegistered(true);
      setMessage("Alerts are enabled on this device.");
    } catch (e) { setMessage((e as Error).message); }
    finally { setBusy(false); }
  }

  async function action(kind: "test" | "unsubscribe") {
    if (!subscription) return;
    setBusy(true);
    try {
      await api(`/notifications/${kind}`, { method: "POST", body: JSON.stringify({ endpoint: subscription.endpoint }) });
      if (kind === "unsubscribe") {
        await subscription.unsubscribe();
        setSubscription(null);
        setRegistered(false);
      }
      setMessage(kind === "test" ? "Test notification sent." : "Alerts are disabled on this device.");
    } catch (e) { setMessage((e as Error).message); }
    finally { setBusy(false); }
  }

  return <section className="notice" aria-label="Phone notifications">
    <div><strong>Phone alerts</strong><p className="muted">Receive water, fish and device alerts on this device. On iPhone, add FISHUT to your Home Screen first.</p></div>
    {!supported ? <span>This browser does not support web push.</span> : config?.enabled ? <div className="row wrap">
      {!registered && <button className="btn small" disabled={busy} onClick={enable}>{subscription ? "Reconnect notifications" : "Enable notifications"}</button>}
      {subscription && <><button className="btn small" disabled={busy} onClick={() => action("test")}>Send test</button>
        <button className="btn small" disabled={busy} onClick={() => action("unsubscribe")}>Disable</button></>}
    </div> : <span className="muted">Notification service is not available yet.</span>}
    {message && <span role="status">{message}</span>}
  </section>;
}
