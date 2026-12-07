// Standalone entry: the desktop launcher opens  <ui>/#api=<base>&token=<token>.
// The fragment is never sent to a server; it is read once here and removed from the address.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QuestionerModule } from "./module";
import { loopbackOrigin } from "./safe-url";

const hash = new URLSearchParams(window.location.hash.slice(1));
// Only the app's own loopback API is accepted; "" = same origin (built app, or the Vite dev proxy).
const apiBase = loopbackOrigin(hash.get("api")) ?? "";
const rawToken = hash.get("token");
const token = rawToken && /^[A-Za-z0-9_-]{16,128}$/.test(rawToken) ? rawToken : undefined;
const view = hash.get("view") ?? undefined; // checked against the known views in App
history.replaceState(null, "", window.location.pathname + window.location.search);

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QuestionerModule apiBase={apiBase} token={token} initialView={view} />
  </StrictMode>,
);
