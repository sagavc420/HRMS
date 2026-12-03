import React from "react";
import ReactDOM from "react-dom/client";
import "@/index.css";
import App from "@/App";
import { registerServiceWorker } from "@/serviceWorkerRegistration";
import { installEntityHeaderInterceptor, setTenantSlug } from "@/lib/entityContext";

installEntityHeaderInterceptor();

// Determine the tenant workspace from the first URL segment (yoursite.com/{slug}).
// Root ("/") is the public directory and "/platform" is the control plane — neither
// is a tenant, so no slug is bound for them.
(() => {
  const first = (window.location.pathname.split("/").filter(Boolean)[0] || "").toLowerCase();
  if (first && first !== "platform") setTenantSlug(first);
  else setTenantSlug("");
})();

const root = ReactDOM.createRoot(document.getElementById("root"));
root.render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);

// Register PWA service worker (offline support, app-shell caching, install prompt)
registerServiceWorker();
