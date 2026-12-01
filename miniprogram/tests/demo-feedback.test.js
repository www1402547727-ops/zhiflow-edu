const assert = require('assert')
const fs = require('fs')
const path = require('path')
const vm = require('vm')

const root = path.join(__dirname, '..')
let currentUser = {}
let navigatedUrl = ''

function createPage(definition) {
  const page = Object.assign({}, definition)
  page.data = JSON.parse(JSON.stringify(definition.data))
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

function commonContext(api) {
  return {
    require(modulePath) {
      if (modulePath === '../../utils/api') return api
      if (modulePath === '../../utils/page-share') return {}
      if (modulePath === '../../utils/count-up') {
        return { run() {}, stopAll() {} }
      }
      if (modulePath === '../../utils/format') {
        return {
          statusClass() {
            return ''
          },
          initials() {
            return '演'
          }
        }
      }
      if (modulePath === '../../utils/tabbar') {
        return { select() {} }
      }
      if (modulePath === '../../utils/demo-feedback') {
        return require(path.join(root, 'utils', 'demo-feedback.js'))
      }
      throw new Error('unexpected module: ' + modulePath)
    },
    getApp() {
      return {
        globalData: {
          token: 'demo-token',
          user: currentUser
        }
      }
    },
    Page(definition) {
      this.definition = definition
    },
    wx: {
      nextTick(callback) {
        callback()
      },
      showToast() {},
      navigateTo(options) {
        navigatedUrl = options.url
      }
    }
  }
}

async function testDemoGuardianHomeFeedback() {
  let definition = null
  const home = {
    date_label: '今天',
    courses: [],
    recent_grades: [],
    summary: { today_total: 0, today_pending: 0 },
    low_hours: [],
    latest_feedback: null
  }
  const context = commonContext({
    async get() {
      return home
    }
  })
  context.Page = (value) => {
    definition = value
  }
  currentUser = {
    role: 'student',
    login_method: 'wechat_guardian',
    demo_mode: true,
    display_name: '演示家长'
  }
  vm.runInNewContext(
    fs.readFileSync(
      path.join(root, 'pages', 'home', 'home.js'),
      'utf8'
    ),
    context
  )

  const page = createPage(definition)
  await page.load()
  assert(page.data.latestFeedback, '演示家长首页应显示示例课堂反馈')
  assert.strictEqual(page.data.latestFeedback.demo_feedback, true)
  assert.strictEqual(
    page.data.latestFeedback.course_label,
    '数学 · 一对一 · 演示学生甲',
    '演示首页应明确课堂反馈对应的课程类型和授课对象'
  )
  assert(
    page.data.latestFeedback.content.indexOf('二次函数') >= 0,
    '示例反馈应包含可查看的真实感内容'
  )
  assert.strictEqual(
    page.data.demoPastCourses.length,
    2,
    '演示端应额外显示两节已上课程'
  )
  assert(
    page.data.demoPastCourses.every(
      (course) =>
        course.status === '已上课' &&
        course.feedback_status === 'published' &&
        course.demo_feedback_id
    ),
    '两节已上课程都应有可打开的课堂反馈'
  )
  assert.strictEqual(
    new Set(
      page.data.demoPastCourses.map((course) => course.demo_feedback_id)
    ).size,
    2,
    '两节已上课程应分别对应不同反馈'
  )

  navigatedUrl = ''
  page.openLatestFeedback()
  assert.strictEqual(
    navigatedUrl,
    '/pages/feedback-detail/feedback-detail?demo=1&feedbackId=9101',
    '点击最新反馈应进入独立的演示详情页'
  )

  navigatedUrl = ''
  page.openCourse({
    currentTarget: {
      dataset: {
        id: page.data.demoPastCourses[1].id,
        demoFeedbackId: page.data.demoPastCourses[1].demo_feedback_id,
        feedbackStatus: 'published'
      }
    }
  })
  assert.strictEqual(
    navigatedUrl,
    '/pages/feedback-detail/feedback-detail?demo=1&feedbackId=9102',
    '点击第二节已上课程应打开它自己对应的反馈'
  )

  currentUser = {
    role: 'student',
    login_method: 'wechat_guardian',
    demo_mode: false,
    display_name: '正式家长'
  }
  const formalPage = createPage(definition)
  await formalPage.load()
  assert.strictEqual(
    formalPage.data.latestFeedback,
    null,
    '正式家长没有反馈时不能看到演示内容'
  )
  assert.strictEqual(
    formalPage.data.demoPastCourses.length,
    0,
    '正式家长不能看到演示课程'
  )
}

function testDemoFeedbackDetail() {
  let definition = null
  const api = {
    async get() {
      throw new Error('演示反馈详情不应请求真实接口')
    }
  }
  const context = commonContext(api)
  context.Page = (value) => {
    definition = value
  }
  currentUser = {
    role: 'student',
    login_method: 'wechat_guardian',
    demo_mode: true,
    display_name: '演示家长'
  }
  vm.runInNewContext(
    fs.readFileSync(
      path.join(root, 'pages', 'feedback-detail', 'feedback-detail.js'),
      'utf8'
    ),
    context
  )

  const page = createPage(definition)
  page.onLoad({ demo: '1' })
  assert.strictEqual(page.data.loading, false)
  assert.strictEqual(page.data.demoFeedback, true)
  assert.strictEqual(page.data.course.subject, '数学')
  assert.strictEqual(page.data.course.target_type_label, '一对一')
  assert.strictEqual(page.data.course.time_label, '19:00–20:00')
  assert(
    page.data.feedback.content.indexOf('课堂练习完成度不错') >= 0,
    '详情页应展示完整的课后反馈'
  )

  const secondPage = createPage(definition)
  secondPage.onLoad({ demo: '1', feedbackId: '9102' })
  assert.strictEqual(secondPage.data.course.target_type_label, '班级课')
  assert.strictEqual(secondPage.data.course.target_name, '演示数学一班')
  assert.strictEqual(secondPage.data.course.time_label, '09:00–10:30')
  assert(
    secondPage.data.feedback.content.indexOf('全等三角形') >= 0,
    '第二节已上课程应打开它自己的课堂反馈'
  )
}

testDemoGuardianHomeFeedback()
  .then(testDemoFeedbackDetail)
  .then(() => console.log('demo feedback tests passed'))
  .catch((error) => {
    console.error(error)
    process.exitCode = 1
  })
