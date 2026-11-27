const workspaces = { ADMIN: '/admin', SELLER: '/seller', DRIVER: '/driver' }

export const roleHome = role => workspaces[role] || '/'

export function loginDestination(role, from) {
  if (role === 'CUSTOMER' && from?.startsWith('/') && !from.startsWith('//') && !Object.values(workspaces).includes(from)) return from
  return roleHome(role)
}
