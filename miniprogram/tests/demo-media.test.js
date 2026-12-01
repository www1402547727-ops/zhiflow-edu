const assert = require('assert')
const fs = require('fs')
const path = require('path')
const vm = require('vm')

const root = path.join(__dirname, '..')
const { withDemoMedia } = require(path.join(
  root,
  'utils',
  'demo-media.js'
))

const guardianMedia = withDemoMedia([], ['paper', 'sheet'], {
  examId: 45,
  studentId: 10
})
assert.strictEqual(guardianMedia.length, 2)
assert.strictEqual(guardianMedia[0].kind, 'paper')
assert.strictEqual(guardianMedia[1].kind, 'sheet')
assert.strictEqual(
  guardianMedia[0].preview_path,
  '/assets/demo/demo-exam-paper.png'
)
assert.strictEqual(
  guardianMedia[1].preview_path,
  '/assets/demo/demo-answer-sheet.png'
)
assert(
  fs.existsSync(
    path.join(root, 'assets', 'demo', 'demo-exam-paper.png')
  ) &&
    fs.existsSync(
      path.join(root, 'assets', 'demo', 'demo-answer-sheet.png')
    ),
  '演示试卷和答题卡图片必须存在'
)

const existingPaper = withDemoMedia(
  [{ kind: 'paper', name: '真实试卷.png' }],
  ['paper', 'sheet'],
  { examId: 45, studentId: 10 }
)
assert.strictEqual(existingPaper.length, 2)
assert.strictEqual(existingPaper[0].name, '真实试卷.png')
assert.strictEqual(existingPaper[1].kind, 'sheet')

let definition = null
const context = {
  require(modulePath) {
    if (modulePath === '../../utils/page-share') return {}
    if (modulePath === '../../utils/api') return {}
    if (modulePath === '../../utils/demo-media') {
      return require(path.join(root, 'utils', 'demo-media.js'))
    }
    if (modulePath === '../../utils/format') {
      return { initials: () => '演' }
    }
    throw new Error('unexpected module: ' + modulePath)
  },
  Page(value) {
    definition = value
  },
  wx: {},
  getApp() {
    return { globalData: {} }
  }
}
vm.runInNewContext(
  fs.readFileSync(
    path.join(root, 'pages', 'grade-detail', 'grade-detail.js'),
    'utf8'
  ),
  context
)

const page = Object.assign({}, definition)
page.data = JSON.parse(JSON.stringify(definition.data))
const prepared = page.prepareInlineMedia([guardianMedia[0]])
assert.strictEqual(
  prepared[0].preview_path,
  '/assets/demo/demo-exam-paper.png'
)
assert.strictEqual(prepared[0].preview_loading, false)
assert.strictEqual(prepared[0].display_label, '试卷照片')
assert.strictEqual(prepared[0].demo_media, true)

const template = fs.readFileSync(
  path.join(root, 'pages', 'grade-detail', 'grade-detail.wxml'),
  'utf8'
)
assert(
  template.indexOf('wx:if="{{showDelete && !item.demo_media}}"') >= 0,
  '演示素材不能在课堂演示中被删除'
)
assert(
  template.indexOf('>演示素材</view>') >= 0,
  '演示图片应有清楚的演示素材标识'
)

console.log('demo media tests passed')
