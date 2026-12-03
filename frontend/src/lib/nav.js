import { getTenantSlug } from './entityContext';

/**
 * Prefix an absolute in-app path with the current tenant slug so hard
 * `window.location.href` navigations land inside the tenant workspace
 * (React Router <Link>/navigate already respect the Router basename).
 */
export const tenantHref = (p) => {
  const s = getTenantSlug();
  if (!s || !p || !p.startsWith('/')) return p;
  return `/${s}${p}`;
};
