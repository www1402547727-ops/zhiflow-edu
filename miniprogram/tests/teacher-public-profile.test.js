const assert = require('assert')
const fs = require('fs')
const path = require('path')

const store = new Map()
global.wx = {
  getStorageSync(key) {
    return store.has(key) ? store.get(key) : ''
  },
  setStorageSync(key, value) {
    store.set(key, value)
  }
}

const profileUtil = require('../utils/teacher-public-profile')

const demo = profileUtil.normalize(profileUtil.DEMO_PROFILE)
assert.strictEqual(demo.name, '演示老师')
assert.strictEqual(demo.subject, '数学')
assert.strictEqual(demo.wechatEnabled, true)
assert.strictEqual(demo.wechat, 'zhiflow_demo')

const saved = profileUtil.saveForTeacher('teacher_a', {
  name: '林老师',
  subject: '数学',
  intro: '关注学习习惯和阶段进步。',
  wechatEnabled: true,
  wechat: 'lin_teacher'
})
assert.strictEqual(saved.wechatEnabled, true)
assert.strictEqual(
  profileUtil.loadForTeacher('teacher_a', '旧名字').name,
  '林老师'
)

const sharePath = profileUtil.buildSharePath({
  ...saved,
  student: '不应出现',
  score: 100,
  school: '不应出现',
  address: '不应出现',
  feedback: '不应出现'
})
assert(sharePath.startsWith('/pages/teacher-profile/teacher-profile?'))
assert(sharePath.indexOf('teacher_a') >= 0)
assert(sharePath.indexOf('lin_teacher') >= 0)
;['student=', 'score=', 'school=', 'address=', 'feedback='].forEach((key) => {
  assert.strictEqual(
    sharePath.indexOf(key),
    -1,
    '分享路径不能包含学生隐私字段：' + key
  )
})

const decoded = profileUtil.fromQuery({
  teacher: encodeURIComponent('teacher_a'),
  name: encodeURIComponent('林老师'),
  subject: encodeURIComponent('数学'),
  intro: encodeURIComponent('关注学习习惯和阶段进步。'),
  wechatEnabled: '1',
  wechat: encodeURIComponent('lin_teacher'),
  demo: '0'
})
assert.strictEqual(decoded.name, '林老师')
assert.strictEqual(decoded.wechat, 'lin_teacher')
assert.strictEqual(decoded.demo, false)

const pageDir = path.join(__dirname, '..', 'pages', 'teacher-profile')
const newSources = [
  path.join(__dirname, '..', 'utils', 'teacher-public-profile.js'),
  path.join(pageDir, 'teacher-profile.js'),
  path.join(pageDir, 'teacher-profile.wxml'),
  path.join(pageDir, 'teacher-profile.wxss')
]
const combined = newSources
  .map((file) => fs.readFileSync(file, 'utf8'))
  .join('\n')
;['价格', '收费', '费用', '购买', '课时费', '¥'].forEach((term) => {
  assert.strictEqual(
    combined.indexOf(term),
    -1,
    '老师名片不能出现价格相关内容：' + term
  )
})

const wxml = fs.readFileSync(path.join(pageDir, 'teacher-profile.wxml'), 'utf8')
assert(wxml.indexOf('open-type="share"') >= 0)
assert(wxml.indexOf('open-type="contact"') >= 0)
assert(wxml.indexOf('演示资料') >= 0)

const mineWxml = fs.readFileSync(
  path.join(__dirname, '..', 'pages', 'mine', 'mine.wxml'),
  'utf8'
)
assert(
  mineWxml.indexOf('推荐老师给朋友') >= 0,
  '家长个人中心页应提供推荐老师入口'
)

console.log('teacher public profile tests passed')
