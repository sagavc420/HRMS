import React, { createContext, useContext } from 'react';

// Holds the current tenant's public info (name, branding, landing) for the
// tenant workspace — set by TenantGate after it validates the slug.
export const TenantContext = createContext(null);

export const useTenant = () => useContext(TenantContext);
