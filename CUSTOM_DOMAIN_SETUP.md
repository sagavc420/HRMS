# SGI HRMS — Custom Domain Setup Guide

This guide covers connecting `hrms.sginstitute.in` (or any custom domain) to your deployed SGI HRMS application **without CORS issues**.

---

## Why the current setup is fragile

By default, the deployed app at `talent-pipeline-65.emergent.host` and your custom domain `hrms.sginstitute.in` are **different origins** to the browser. Even one character difference triggers CORS rules:

| Browser sees as same? | Frontend URL | API URL |
|----------------------|--------------|---------|
| ❌ Different origins  | `https://hrms.sginstitute.in/login` | `https://talent-pipeline-65.emergent.host/api/auth/login` |
| ✅ Same origin        | `https://hrms.sginstitute.in/login` | `https://hrms.sginstitute.in/api/auth/login` |

When origins are different + credentials are involved, browsers silently reject requests → users see *"Cannot connect to server"*.

---

## 🎯 The Goal: Make Frontend and API Same-Origin

We want both `hrms.sginstitute.in` AND `hrms.sginstitute.in/api/*` to be served from the same domain.

---

## Step 1 — Confirm DNS is set up correctly

Your DNS provider (GoDaddy / Cloudflare / wherever you registered `sginstitute.in`) should have a CNAME or A record pointing `hrms` to your Emergent deployment.

Verify with this command in your terminal:
```bash
nslookup hrms.sginstitute.in
```

You should see it resolve to an Emergent IP / domain. If not, contact your DNS admin.

---

## Step 2 — Set the production environment variable

In your **Emergent Deployment Settings** (usually Profile → Deployments → SGI HRMS → Environment Variables):

Add or update:
```
REACT_APP_BACKEND_URL=https://hrms.sginstitute.in
```

(Replace with your actual domain. **No trailing slash.**)

While you're there, also confirm these are set:
```
RESEND_API_KEY=re_TCfVt7kf_5ak9md7mbQWhRUMQkdc1y1Lm
SENDER_EMAIL=hrms@sginstitute.in
```

---

## Step 3 — Redeploy

Click **Deploy** in the Emergent panel. The frontend will rebuild with the new `REACT_APP_BACKEND_URL` baked in (env vars in React apps are baked at build time, NOT read at runtime).

After deploy completes:
- Open `hrms.sginstitute.in/api/` in browser → should return `{"message": "HRMS API is running", "version": "2.0.0"}`
- Open `hrms.sginstitute.in/login` → login should work with saved credentials, no "Cannot connect to server" errors

---

## Step 4 — Tell faculty to clear their PWA cache

Faculty who installed the app from `talent-pipeline-65.emergent.host` will have an OLD service worker pointing to the wrong API. After redeploy:

**Option A — Easy: Reinstall**
1. Long-press the SGI HRMS icon → Uninstall / Remove
2. Open `hrms.sginstitute.in` in Chrome/Safari
3. Re-add to Home Screen (instructions in the install message)

**Option B — Just hard-refresh**
1. Open the installed PWA
2. Pull-to-refresh OR force-close + reopen the app
3. The service worker auto-updates within ~30 seconds

---

## Troubleshooting

### Still seeing "Cannot connect to server"?
Open Chrome DevTools (or Safari Web Inspector on iOS) → Network tab → try login → look at the failing request:
- **Status 0 / CORS error**: env var wasn't applied — re-check `REACT_APP_BACKEND_URL` in deployment settings, then redeploy
- **Status 401**: CORS is fine — the email/password is genuinely wrong
- **Status 5xx**: Backend issue — check Emergent deployment logs

### "Cannot find Environment Variables panel"
Contact **Emergent Support** — some accounts need them to enable the env-vars panel for your deployment.

### "Login works on emergent.host but not on hrms.sginstitute.in"
That's the exact CORS bug fix you're implementing. Complete Steps 2 + 3 above.

---

## Summary checklist

- [ ] DNS resolves `hrms.sginstitute.in` to your Emergent deployment
- [ ] `REACT_APP_BACKEND_URL=https://hrms.sginstitute.in` set in production env
- [ ] `RESEND_API_KEY` + `SENDER_EMAIL` set in production env
- [ ] **Redeploy** clicked
- [ ] `hrms.sginstitute.in/api/` returns the JSON message
- [ ] Login works on `hrms.sginstitute.in`
- [ ] Faculty PWAs refreshed or reinstalled
