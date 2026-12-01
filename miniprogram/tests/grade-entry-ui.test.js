const assert = require('assert')
const fs = require('fs')
const path = require('path')
const vm = require('vm')

const pageRoot = path.join(__dirname, '..', 'pages', 'grade-entry')
const script = fs.readFileSync(path.join(pageRoot, 'grade-entry.js'), 'utf8')
const template = fs.readFileSync(path.join(pageRoot, 'grade-entry.wxml'), 'utf8')
let pageDefinition = null
let savedRequest = null
let lastToast = null
let persistedReport = null
let omitAnalysisOnRead = false
let navigatedBack = false
const api = {
  async get(path) {
    if (path.indexOf('/api/student-report/') === 0) {
      if (!persistedReport) return { items: [] }
      const item = { ...persistedReport }
      if (omitAnalysisOnRead) {
        item.wrong_qs = ''
        item.reasons = ''
        item.knowledge = ''
        item.note = ''
      }
      return { items: [item] }
    }
    return { exam: {}, students: [] }
  },
  async post(path, payload) {
    parsedRequest = { path, payload }
    return {
      wrong_qs: '',
      reasons: '',
      knowledge: '',
      note: '',
      score: null
    }
  },
  async put(path, payload) {
    savedRequest = { path, payload }
    persistedReport = {
      ...payload,
      id: 10,
      exam_id: 40
    }
    return { exam: {}, students: [] }
  }
}
let parsedRequest = null

vm.runInNewContext(script, {
  require(modulePath) {
    if (modulePath === '../../utils/page-share') return {}
    if (modulePath === '../../utils/api') return api
    throw new Error('unexpected module: ' + modulePath)
  },
  Page(definition) {
    pageDefinition = definition
  },
  wx: {
    showToast(options) {
      lastToast = options
    },
    navigateBack() {
      navigatedBack = true
    },
    setNavigationBarTitle() {},
    pageScrollTo() {},
    hideKeyboard() {}
  },
  setTimeout() {}
})

function createPage() {
  const page = Object.assign({}, pageDefinition)
  page.data = JSON.parse(JSON.stringify(pageDefinition.data))
  page.setData = function setData(update, callback) {
    Object.entries(update).forEach(([key, value]) => {
      const parts = key.split('.')
      let target = this.data
      parts.slice(0, -1).forEach((part) => {
        target = target[part]
      })
      target[parts[parts.length - 1]] = value
    })
    if (callback) callback()
  }
  return page
}

assert(
  script.indexOf('已填入下方表单') < 0,
  '快速填写实际写入上方表单，不能继续提示下方表单'
)
assert(
  script.indexOf("title: '已填入上方表单'") >= 0,
  '解析成功后应明确提示已填入上方表单'
)
assert(
  script.indexOf('wx.pageScrollTo({ scrollTop: 0, duration: 260 })') >= 0,
  '解析成功后应回到上方表单让老师看到填写结果'
)
assert(
  script.indexOf('未识别到可填内容') >= 0,
  '没有解析出字段时不能误报成功'
)
assert(
  script.indexOf("loadError: error.message || '成绩详情加载失败，请重试'") >=
    0,
  '加载失败时应保留可展示的错误信息'
)
assert(
  template.indexOf('wx:elif="{{loadError}}"') >= 0,
  '成绩表单加载失败时应显示错误状态'
)
assert(
  template.indexOf('bindtap="load">重新加载</button>') >= 0,
  '错误状态应提供重新加载入口'
)
assert(
  template.indexOf('wx:if="{{!loading && !loadError}}"') >= 0,
  '成绩表单不可用时不应继续展示快速填写'
)
assert(
  template.indexOf('maxlength="5000"') >= 0,
  '快速填写不能继续使用微信 textarea 默认的 140 字上限'
)
assert(
  template.indexOf('{{parseText.length}} / 5000') >= 0,
  '快速填写应显示字数，避免长文本被截断后没有提示'
)
assert(
  script.indexOf("field === 'score' && String(value || '').trim()") >= 0,
  '填写分数后应自动切换为已录入，不能继续按未录入保存'
)
assert(
  script.indexOf("form.status === '缺考'") >= 0 &&
    script.indexOf("? '已录入'") >= 0,
  '保存前应再次根据分数校正成绩状态，同时保留缺考状态'
)
assert(
  script.indexOf("title: '请填写分数或选择缺考'") >= 0,
  '没有分数且不是缺考时不能误报保存成功'
)
assert(
  template.indexOf('填写分数后自动标记为“已录入”') >= 0,
  '页面应明确提示填写分数后的状态变化'
)
assert(
  script.indexOf("this._formDraft = form") >= 0 &&
    script.indexOf("this._parseTextDraft = value") >= 0,
  '输入事件必须同步写入本地草稿，避免点保存时读到旧表单'
)
assert(
  template.indexOf('data-field="note" bindinput="onInput" bindblur="onInput"') >=
    0 &&
    template.indexOf('bindinput="onParseInput"') >= 0 &&
    template.indexOf('bindblur="onParseInput"') >= 0,
  '输入框和快速填写区都应在失焦时再次同步最新内容'
)
assert(
  script.indexOf('/api/student-report/') >= 0 &&
    script.indexOf("throw new Error('分析内容未保存成功，请重试')") >= 0,
  '保存后必须从学生报告接口读回并核验分析内容'
)

async function testSaveStatusCorrection() {
  persistedReport = null
  omitAnalysisOnRead = false
  const inputPage = createPage()
  inputPage.onInput({
    currentTarget: { dataset: { field: 'score' } },
    detail: { value: '88' }
  })
  assert.strictEqual(inputPage.data.form.status, '已录入')
  assert.strictEqual(inputPage.data.statusIndex, 1)

  const page = createPage()
  page.data.examId = 40
  page.data.studentId = 10
  page.data.form.score = 99
  page.data.form.status = '未录入'
  await page.save()
  assert(savedRequest, '填写分数后应调用保存接口')
  assert.strictEqual(
    savedRequest.payload.status,
    '已录入',
    '保存时应把已填分数的状态校正为已录入'
  )

  const emptyPage = createPage()
  savedRequest = null
  emptyPage.data.form.status = '未录入'
  emptyPage.data.form.score = ''
  await emptyPage.save()
  assert.strictEqual(savedRequest, null, '没有分数且不是缺考时不应调用保存接口')
  assert.strictEqual(lastToast.title, '请填写分数或选择缺考')
}

async function testQuickTextSavedWithEmptyForm() {
  const parsedPage = createPage()
  parsedPage.data.examId = 40
  parsedPage.data.studentId = 10
  parsedPage.data.parseText = '得分：81\n错因：计算错误\n分析：步骤需要加强'
  parsedPage._parseTextDraft =
    '得分：81\n错因：计算错误\n分析：步骤需要加强'
  parsedRequest = null
  savedRequest = null
  api.post = async (path, payload) => {
    parsedRequest = { path, payload }
    return {
      wrong_qs: '',
      reasons: '计算错误',
      knowledge: '',
      note: '步骤需要加强',
      score: 81
    }
  }
  await parsedPage.save()
  assert(parsedRequest, '保存快速填写内容时应先调用解析接口')
  assert.strictEqual(savedRequest.payload.score, '81')
  assert.strictEqual(savedRequest.payload.status, '已录入')
  assert.strictEqual(savedRequest.payload.reasons, '计算错误')
  assert.strictEqual(savedRequest.payload.note, '步骤需要加强')

  const fallbackPage = createPage()
  fallbackPage.data.examId = 40
  fallbackPage.data.studentId = 10
  fallbackPage.data.form.score = '90'
  fallbackPage.data.parseText = '课堂表现认真，计算速度还需要提高。'
  fallbackPage._parseTextDraft =
    '课堂表现认真，计算速度还需要提高。'
  fallbackPage._formDraft = { ...fallbackPage.data.form }
  savedRequest = null
  api.post = async () => ({
    wrong_qs: '',
    reasons: '',
    knowledge: '',
    note: '',
    score: null
  })
  await fallbackPage.save()
  assert.strictEqual(
    savedRequest.payload.note,
    '课堂表现认真，计算速度还需要提高。',
    '无法拆分时应把快速填写全文保存到试卷分析'
  )
}

async function testLoadHydratesAnalysisFromStudentReport() {
  persistedReport = null
  const defaultGet = api.get
  api.get = async function get(path) {
    if (path.indexOf('/api/grades/') === 0) {
      return {
        exam: { id: 40, name: '期中考试' },
        students: [
          {
            id: 10,
            name: '测试学生',
            score: 88,
            status: '已录入'
          }
        ]
      }
    }
    if (path.indexOf('/api/student-report/') === 0) {
      return {
        items: [
          {
            id: 40,
            exam_id: 40,
            score: 88,
            status: '已录入',
            wrong_qs: '5,8',
            reasons: '计算错误',
            knowledge: '二次函数',
            note: '步骤需要加强'
          }
        ]
      }
    }
    return { items: [] }
  }

  const page = createPage()
  page.data.examId = 40
  page.data.studentId = 10
  await page.load()
  assert.strictEqual(page.data.form.score, '88')
  assert.strictEqual(page.data.form.wrong_qs, '5,8')
  assert.strictEqual(page.data.form.reasons, '计算错误')
  assert.strictEqual(page.data.form.knowledge, '二次函数')
  assert.strictEqual(page.data.form.note, '步骤需要加强')
  api.get = defaultGet
}

async function testImmediateSaveUsesLatestLocalDrafts() {
  const page = createPage()
  page.data.examId = 40
  page.data.studentId = 10
  page._formDraft = { ...page.data.form }
  page._parseTextDraft = ''
  page.setData = function setDataStale() {
    // 真机上输入后立刻点保存时，页面渲染数据可能还没完成同步。
  }
  page.onInput({
    currentTarget: { dataset: { field: 'score' } },
    detail: { value: '93' }
  })
  page.onInput({
    currentTarget: { dataset: { field: 'wrong_qs' } },
    detail: { value: '3,9' }
  })
  page.onInput({
    currentTarget: { dataset: { field: 'reasons' } },
    detail: { value: '审题不仔细' }
  })
  page.onInput({
    currentTarget: { dataset: { field: 'knowledge' } },
    detail: { value: '相似三角形' }
  })
  page.onInput({
    currentTarget: { dataset: { field: 'note' } },
    detail: { value: '完整分析内容必须和分数一起保存。' }
  })

  savedRequest = null
  await page.save()
  assert(savedRequest, '立即点击保存时仍应提交表单')
  assert.strictEqual(savedRequest.payload.score, '93')
  assert.strictEqual(savedRequest.payload.wrong_qs, '3,9')
  assert.strictEqual(savedRequest.payload.reasons, '审题不仔细')
  assert.strictEqual(savedRequest.payload.knowledge, '相似三角形')
  assert.strictEqual(
    savedRequest.payload.note,
    '完整分析内容必须和分数一起保存。'
  )
}

async function testSaveFailsWhenAnalysisCannotBeReadBack() {
  const page = createPage()
  page.data.examId = 40
  page.data.studentId = 10
  page._formDraft = {
    score: '91',
    status: '已录入',
    wrong_qs: '7',
    reasons: '粗心',
    knowledge: '函数',
    note: '保存后应当能读回这段分析。'
  }
  page._parseTextDraft = ''
  omitAnalysisOnRead = true
  navigatedBack = false
  lastToast = null
  await page.save()
  assert.strictEqual(lastToast.title, '分析内容未保存成功，请重试')
  assert.strictEqual(navigatedBack, false, '分析未落库时不能跳回上一页')
  omitAnalysisOnRead = false
}

testSaveStatusCorrection()
  .then(testQuickTextSavedWithEmptyForm)
  .then(testLoadHydratesAnalysisFromStudentReport)
  .then(testImmediateSaveUsesLatestLocalDrafts)
  .then(testSaveFailsWhenAnalysisCannotBeReadBack)
  .then(() => console.log('grade entry UI tests passed'))
  .catch((error) => {
    console.error(error)
    process.exitCode = 1
  })
