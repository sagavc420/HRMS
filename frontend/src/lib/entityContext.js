/**
 * Request interceptors for multi-institute (X-Entity-Id) and multi-tenant
 * (X-Tenant-Slug) support. A single patch of window.fetch adds both headers to
 * same-origin /api/* calls (tenant header is skipped for /api/platform and
 * /api/public, which talk to the control plane directly).
 */
const KEY = 'hrms-active-entity';
const TENANT_KEY = 'hrms-tenant-slug';

export const getActiveEntityId = () => {
  try { return localStorage.getItem(KEY) || ''; } catch { return ''; }
};

export const setActiveEntityId = (entityId) => {
  try {
    if (entityId) localStorage.setItem(KEY, entityId);
    else localStorage.removeItem(KEY);
  } catch { /* storage unavailable */ }
};

let _tenantSlug = '';
export const getTenantSlug = () => {
  if (_tenantSlug) return _tenantSlug;
  try { return localStorage.getItem(TENANT_KEY) || ''; } catch { return ''; }
};
export const setTenantSlug = (slug) => {
  _tenantSlug = slug || '';
  try {
    if (slug) localStorage.setItem(TENANT_KEY, slug);
    else localStorage.removeItem(TENANT_KEY);
  } catch { /* storage unavailable */ }
};

let installed = false;

export function installEntityHeaderInterceptor() {
  if (installed || typeof window === 'undefined' || !window.fetch) return;
  installed = true;
  const original = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    if (!url.includes('/api/')) return original(input, init);

    const entityId = getActiveEntityId();
    const slug = getTenantSlug();
    const isControlPlane = url.includes('/api/platform') || url.includes('/api/public');
    const needEntity = entityId && !isControlPlane;
    const needTenant = slug && !isControlPlane;
    if (!needEntity && !needTenant) return original(input, init);

    const headers = new Headers((init && init.headers) || (input instanceof Request ? input.headers : undefined));
    if (needEntity) headers.set('X-Entity-Id', entityId);
    if (needTenant && !headers.has('X-Tenant-Slug')) headers.set('X-Tenant-Slug', slug);
    return original(input, { ...init, headers });
  };
}
