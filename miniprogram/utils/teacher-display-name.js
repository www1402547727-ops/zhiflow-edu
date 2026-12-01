const STORAGE_PREFIX = 'zhiflow.teacherDisplayName.'

function storage() {
  return typeof wx === 'undefined' ? null : wx
}

function storageKey(user) {
  const username = String((user && user.username) || '').trim()
  return username ? STORAGE_PREFIX + username : ''
}

function canChange(user) {
  return Boolean(user && user.role === 'teacher' && !user.demo_mode)
}

function getLocal(user) {
  if (!canChange(user)) return ''
  const key = storageKey(user)
  const store = storage()
  if (!key || !store) return ''
  return String(store.getStorageSync(key) || '').trim()
}

function apply(user) {
  const localName = getLocal(user)
  if (!localName) return { ...(user || {}) }
  return {
    ...(user || {}),
    display_name: localName
  }
}

function remember(user, displayName) {
  const key = storageKey(user)
  const store = storage()
  const value = String(displayName || '').trim()
  if (!canChange(user) || !key || !store || !value) return
  store.setStorageSync(key, value)
}

function forget(user) {
  const key = storageKey(user)
  const store = storage()
  if (!key || !store) return
  store.removeStorageSync(key)
}

function isEndpointUnavailable(error) {
  if (!error) return false
  return (
    error.statusCode === 404 ||
    error.statusCode === 405 ||
    error.code === 'not_found' ||
    error.code === 'method_not_allowed'
  )
}

module.exports = {
  apply,
  canChange,
  forget,
  getLocal,
  isEndpointUnavailable,
  remember
}
