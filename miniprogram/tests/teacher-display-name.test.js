const assert = require('assert')

const store = new Map()

global.wx = {
  getStorageSync(key) {
    return store.has(key) ? store.get(key) : ''
  },
  setStorageSync(key, value) {
    store.set(key, value)
  },
  removeStorageSync(key) {
    store.delete(key)
  }
}

const teacherDisplayName = require('../utils/teacher-display-name')

const teacher = {
  username: 'teacher_a',
  role: 'teacher',
  display_name: 'teacher_a'
}

assert.strictEqual(teacherDisplayName.canChange(teacher), true)
assert.strictEqual(
  teacherDisplayName.canChange({ ...teacher, demo_mode: true }),
  false
)
assert.strictEqual(
  teacherDisplayName.canChange({ ...teacher, role: 'student' }),
  false
)

teacherDisplayName.remember(teacher, '林老师')
assert.strictEqual(teacherDisplayName.getLocal(teacher), '林老师')
assert.strictEqual(teacherDisplayName.apply(teacher).display_name, '林老师')
assert.strictEqual(teacher.display_name, 'teacher_a')

teacherDisplayName.forget(teacher)
assert.strictEqual(teacherDisplayName.getLocal(teacher), '')
assert.strictEqual(teacherDisplayName.apply(teacher).display_name, 'teacher_a')

assert.strictEqual(
  teacherDisplayName.isEndpointUnavailable({ statusCode: 404 }),
  true
)
assert.strictEqual(
  teacherDisplayName.isEndpointUnavailable({ statusCode: 405 }),
  true
)
assert.strictEqual(
  teacherDisplayName.isEndpointUnavailable({ statusCode: 500 }),
  false
)

console.log('teacher display name tests passed')
