const assert = require('assert')
const fs = require('fs')
const path = require('path')
const vm = require('vm')

const root = path.join(__dirname, '..')

function createPage(definition) {
  const page = Object.assign({}, definition)
  page.data = JSON.parse(JSON.stringify(definition.data))
  page.setData = function setData(update, callback) {
    Object.entries(update).forEach(([key, value]) => {
      this.data[key] = value
    })
    if (callback) callback()
  }
  return page
}

function loadDefinition() {
  let definition = null
  const context = {
    require(modulePath) {
      if (modulePath === '../../utils/api') return { get() {} }
      if (modulePath === '../../utils/page-share') return {}
      if (modulePath === '../../utils/count-up') {
        return { run() {}, stopAll() {} }
      }
      if (modulePath === '../../utils/tabbar') {
        return { select() {} }
      }
      throw new Error('unexpected module: ' + modulePath)
    },
    Page(value) {
      definition = value
    },
    wx: {
      nextTick(callback) {
        callback()
      }
    }
  }
  vm.runInNewContext(
    fs.readFileSync(path.join(root, 'pages', 'grades', 'grades.js'), 'utf8'),
    context
  )
  return definition
}

function gradeItem(options) {
  return {
    id: options.id,
    exam_id: options.id,
    name: options.name,
    grouped_title: options.category || options.name,
    exam_date: options.date,
    month: options.date.slice(5, 7) + '月',
    day: options.date.slice(8, 10),
    subject: options.subject,
    grade: options.grade,
    category: options.category || '',
    school: options.school,
    full_score: 100,
    score: null,
    average: null,
    averageText: '—',
    recorded_count: 0,
    expected_count: 1,
    has_score: false
  }
}

function buildPage() {
  const page = createPage(loadDefinition())
  page.setData({
    isTeacher: true,
    items: [
      gradeItem({
        id: 1,
        name: '十一学校最新考试',
        date: '2026-11-14',
        subject: '数学',
        grade: '初三',
        category: '月考',
        school: '十一学校'
      }),
      gradeItem({
        id: 2,
        name: '宝一中考试',
        date: '2026-11-13',
        subject: '数学',
        grade: '初二',
        category: '期中',
        school: '宝一中'
      }),
      gradeItem({
        id: 3,
        name: '十一学校物理考试',
        date: '2026-11-12',
        subject: '物理',
        grade: '初二',
        category: '月考',
        school: '十一学校'
      }),
      gradeItem({
        id: 4,
        name: '经二路小学考试',
        date: '2026-11-11',
        subject: '数学',
        grade: '六年级',
        category: '单元测',
        school: '经二路小学'
      }),
      gradeItem({
        id: 5,
        name: '十一学校初一数学考试',
        date: '2026-11-10',
        subject: '数学',
        grade: '',
        category: '周测',
        school: '十一学校'
      }),
      gradeItem({
        id: 6,
        name: '十一学校初三英语考试',
        date: '2026-11-09',
        subject: '英语',
        grade: '初三',
        category: '模拟',
        school: '十一学校'
      })
    ]
  })
  page.applyFilter()
  return page
}

function testSchoolGroups() {
  const page = buildPage()
  assert.strictEqual(page.data.schoolGroups.length, 3, '所有学校都应保留')
  assert.strictEqual(
    JSON.stringify(page.data.schoolGroups.map((group) => group.school)),
    JSON.stringify(['十一学校', '宝一中', '经二路小学']),
    '学校应按最近考试日期排列'
  )
  assert.strictEqual(
    page.data.schoolGroups[0].expanded,
    true,
    '默认展开最近有考试的学校'
  )
  assert(
    page.data.schoolGroups.slice(1).every((group) => !group.expanded),
    '其他学校默认收起但学校标题仍然显示'
  )
  const firstSchool = page.data.schoolGroups[0]
  assert.strictEqual(
    JSON.stringify(firstSchool.gradeGroups.map((group) => group.grade)),
    JSON.stringify(['初二', '初三', '未设置年级']),
    '学校内应按年级顺序分组，未设置年级放在最后'
  )
  assert.strictEqual(
    firstSchool.gradeGroups.find((group) => group.grade === '初三').expanded,
    true,
    '默认应展开最近有考试的年级'
  )
  assert.strictEqual(
    firstSchool.gradeGroups.find((group) => group.grade === '初二').expanded,
    false,
    '其他年级默认收起'
  )
  const gradeThree = firstSchool.gradeGroups.find(
    (group) => group.grade === '初三'
  )
  assert.strictEqual(
    JSON.stringify(gradeThree.subjectGroups.map((group) => group.subject)),
    JSON.stringify(['数学', '英语']),
    '年级内应按学科分组'
  )
  assert.strictEqual(
    gradeThree.subjectGroups.find((group) => group.subject === '数学').expanded,
    true,
    '默认应展开最近有考试的学科'
  )
  assert.strictEqual(
    gradeThree.subjectGroups.find((group) => group.subject === '英语').expanded,
    false,
    '其他学科默认收起'
  )
  assert.strictEqual(
    firstSchool.gradeGroups[0].items[0].grouped_title,
    '月考',
    '学科组内标题不再重复年级和学科'
  )
  assert.strictEqual(
    firstSchool.gradeGroups[2].items[0].grouped_title,
    '周测',
    '未设置年级的考试仍需保留'
  )

  page.toggleSchool({
    currentTarget: { dataset: { key: '宝一中' } }
  })
  assert.strictEqual(
    page.data.schoolGroups.find((group) => group.key === '宝一中').expanded,
    true,
    '可以单独展开某个学校'
  )

  page.toggleGrade({
    currentTarget: {
      dataset: { schoolKey: '十一学校', gradeKey: '初二' }
    }
  })
  const gradeTwo = page.data.schoolGroups
    .find((group) => group.key === '十一学校')
    .gradeGroups.find((group) => group.grade === '初二')
  assert.strictEqual(gradeTwo.expanded, true, '可以单独展开某个年级')

  page.toggleSubject({
    currentTarget: {
      dataset: {
        schoolKey: '十一学校',
        gradeKey: '初二',
        subjectKey: '物理'
      }
    }
  })
  const gradeTwoAfterToggle = page.data.schoolGroups
    .find((group) => group.key === '十一学校')
    .gradeGroups.find((group) => group.grade === '初二')
  assert.strictEqual(
    gradeTwoAfterToggle.subjectGroups.find(
      (group) => group.subject === '物理'
    ).expanded,
    true,
    '可以单独展开某个学科'
  )

  page.toggleAllSchools()
  assert(
    page.data.schoolGroups.every(
      (school) =>
        school.expanded &&
        school.gradeGroups.every(
          (grade) =>
            grade.expanded &&
            grade.subjectGroups.every((subject) => subject.expanded)
        )
    ),
    '全部展开后学校、年级和学科都展开'
  )
  assert.strictEqual(page.data.allSchoolsExpanded, true)

  page.toggleAllSchools()
  assert(
    page.data.schoolGroups.every(
      (school) =>
        !school.expanded &&
        school.gradeGroups.every(
          (grade) =>
            !grade.expanded &&
            grade.subjectGroups.every((subject) => !subject.expanded)
        )
    ),
    '全部收起后学校、年级和学科都收起'
  )
  assert.strictEqual(page.data.allSchoolsExpanded, false)
}

function testSubjectFilterKeepsAllSchools() {
  const page = buildPage()
  page.data.subjectFilter = '数学'
  page.applyFilter()

  assert.strictEqual(
    page.data.schoolGroups.length,
    3,
    '筛选数学后仍显示所有有数学考试的学校'
  )
  assert.strictEqual(
    page.data.schoolGroups.find((group) => group.key === '十一学校').count,
    2,
    '学校标题中的场数应随科目筛选更新'
  )
  assert(
    page.data.schoolGroups.every((group) =>
      group.items.every((item) => item.subject === '数学')
    ),
    '每个学校分组内只显示当前科目的考试'
  )
}

function testGroupedTemplate() {
  const template = fs.readFileSync(
    path.join(root, 'pages', 'grades', 'grades.wxml'),
    'utf8'
  )
  assert(template.includes('{{group.school}}'), '模板应显示每个学校胶囊标题')
  assert(
    template.includes('bindtap="selectSchool"') &&
      template.includes('bindtap="toggleSchoolDrawer"'),
    '模板应支持顶部学校胶囊切换与九宫格全部抽屉'
  )
  assert(
    template.includes('school-hero-stage') &&
      template.includes('{{activeSchoolGroup.school}}'),
    '模板应包含翡翠毛玻璃当前学校主舞台卡'
  )
  assert(
    template.includes('bindtap="selectSchoolSubject"') &&
      template.includes('bindtap="selectSchoolGrade"') &&
      template.includes('bindtap="selectExamCategory"'),
    '模板应支持主舞台单科锁定、年级筛选及排法二考类胶囊快筛'
  )
  assert(
    template.includes('float-exam-stamp--deep') &&
      template.includes('float-exam-stamp--mint') &&
      template.includes('{{exam.displayTitle}}'),
    '悬浮考试卡应支持深浅双色日历印章与去冗余标题'
  )
  assert(
    !template.includes('wx:if="{{isTeacher && subjects.length > 1}}"'),
    '教师端顶部应移除与学校内单科锁定重复的全局科目条'
  )
  assert(
    !template.includes('{{exam.badgeText}}'),
    '悬浮考试卡不应再重复印刷科目名'
  )
  assert(
    template.includes('wx:for="{{activeSchoolExams}}"') &&
      template.includes('wx:for-item="exam"'),
    '考试列表应直接平铺当前锁定科目的考试，消除多层套娃折叠'
  )
  assert(
    template.includes('float-exam-prog-fill') &&
      template.includes('{{exam.progressText}}'),
    '悬浮考试卡应包含录分进度微光条'
  )

  const page = buildPage()
  assert.strictEqual(page.data.activeSchoolKey, '十一学校')
  assert.strictEqual(
    page.data.activeSubjectKey,
    '数学',
    '十一学校最新考试为数学，进入时应默认锁定单科数学，不与物理/英语混排'
  )
  assert.strictEqual(page.data.activeStageMeta.singleSubject, false)
  assert.strictEqual(page.data.activeStageMeta.singleGrade, false)
  assert.strictEqual(page.data.activeStageMeta.showCategoryBar, true)
  assert.strictEqual(page.data.activeSchoolExams.length, 2)
  assert(
    page.data.activeSchoolExams.every((exam) => exam.subject === '数学'),
    '锁定数学后列表里应只有数学考试'
  )
  assert.strictEqual(
    page.data.activeSchoolExams.find((exam) => exam.category === '月考').isMajorExam,
    true,
    '月考应使用深翡翠大考印章'
  )
  assert.strictEqual(
    page.data.activeSchoolExams.find((exam) => exam.category === '周测').isMajorExam,
    false,
    '周测应使用浅薄荷小测印章'
  )

  page.selectExamCategory({
    currentTarget: { dataset: { category: '月考' } }
  })
  assert.strictEqual(page.data.activeCategoryFilter, '月考')
  assert.strictEqual(page.data.activeSchoolExams.length, 1)
  assert.strictEqual(page.data.activeSchoolExams[0].category, '月考')

  page.selectExamCategory({
    currentTarget: { dataset: { category: '周测' } }
  })
  assert.strictEqual(page.data.activeCategoryFilter, '周测')
  assert.strictEqual(page.data.activeSchoolExams.length, 1)
  assert.strictEqual(page.data.activeSchoolExams[0].category, '周测')

  page.selectSchoolGrade({
    currentTarget: { dataset: { grade: '初三' } }
  })
  assert.strictEqual(page.data.activeGradeFilter, '初三')
  assert.strictEqual(page.data.activeSchoolExams.length, 1)

  page.selectSchoolSubject({
    currentTarget: { dataset: { subject: '物理' } }
  })
  assert.strictEqual(page.data.activeSubjectKey, '物理')
  assert.strictEqual(page.data.activeStageMeta.singleGrade, true)
  assert.strictEqual(page.data.activeSchoolExams.length, 1)
  assert.strictEqual(page.data.activeSchoolExams[0].subject, '物理')

  page.selectSchool({
    currentTarget: { dataset: { key: '宝一中' } }
  })
  assert.strictEqual(page.data.activeSchoolKey, '宝一中')
  assert.strictEqual(
    page.data.activeStageMeta.singleSubject,
    true,
    '宝一中仅教数学，单科时应标记为 singleSubject 自动精简'
  )
  assert.strictEqual(
    page.data.activeStageMeta.singleGrade,
    true,
    '宝一中只有初二1个年级，应标记为 singleGrade 自动隐藏多余筛选'
  )
  assert.strictEqual(
    page.data.activeStageMeta.showCategoryBar,
    false,
    '宝一中只有1场考试，应自动隐藏多余考类胶囊条'
  )
  assert.strictEqual(page.data.activeSchoolExams.length, 1)
}

function testAcademicYearArchiving() {
  const gradesTemplate = fs.readFileSync(
    path.join(root, 'pages', 'grades', 'grades.wxml'),
    'utf8'
  )
  const detailTemplate = fs.readFileSync(
    path.join(root, 'pages', 'grade-detail', 'grade-detail.wxml'),
    'utf8'
  )
  assert(
    gradesTemplate.includes('bindtap="selectAcademicYear"') &&
      gradesTemplate.includes('archive-freeze-banner'),
    '成绩页模板应包含学年归档切换栏与往年归档提示条'
  )
  assert(
    detailTemplate.includes('exam.roster_frozen'),
    '成绩详情页应展示往年归档名单冻结说明'
  )

  const singleYearPage = buildPage()
  assert.strictEqual(
    singleYearPage.data.showAcademicYearBar,
    false,
    '只有一个学年的数据时，学年切换栏应自动隐藏'
  )

  const multiYearPage = createPage(loadDefinition())
  multiYearPage.setData({
    isTeacher: true,
    items: [
      gradeItem({
        id: 101,
        name: '新学年十一学校期中',
        date: '2026-11-15',
        subject: '数学',
        grade: '初三',
        category: '期中',
        school: '十一学校'
      }),
      gradeItem({
        id: 102,
        name: '去年十一学校期末',
        date: '2026-06-20',
        subject: '数学',
        grade: '初二',
        category: '期末',
        school: '十一学校'
      }),
      gradeItem({
        id: 103,
        name: '去年宝一中月考',
        date: '2025-11-18',
        subject: '数学',
        grade: '初二',
        category: '月考',
        school: '宝一中'
      })
    ]
  })
  multiYearPage.applyFilter()

  assert.strictEqual(
    multiYearPage.data.showAcademicYearBar,
    true,
    '跨学年时应自动出现学年归档切换栏'
  )
  assert.strictEqual(
    JSON.stringify(multiYearPage.data.academicYearTabs.map((t) => t.key)),
    JSON.stringify(['2026', '2025']),
    '学年胶囊应按从新到旧排列'
  )
  assert.strictEqual(multiYearPage.data.activeAcademicYear, '2026')
  assert.strictEqual(multiYearPage.data.activeAcademicYearArchived, false)
  assert.strictEqual(
    multiYearPage.data.activeSchoolExams.map((e) => e.id).join(','),
    '101',
    '本学年视图只显示本学年考试，不混入去年考试'
  )

  multiYearPage.selectAcademicYear({
    currentTarget: { dataset: { year: '2025' } }
  })
  assert.strictEqual(multiYearPage.data.activeAcademicYear, '2025')
  assert.strictEqual(
    multiYearPage.data.activeAcademicYearArchived,
    true,
    '切换到往年学年后应显示归档提示状态'
  )
  assert.strictEqual(
    multiYearPage.data.schoolGroups.length,
    2,
    '往年归档里所有考过试的学校都应完整可查'
  )
  assert.strictEqual(
    multiYearPage.data.activeSchoolExams.map((e) => e.id).join(','),
    '102'
  )
}

testSchoolGroups()
testSubjectFilterKeepsAllSchools()
testGroupedTemplate()
testAcademicYearArchiving()
console.log('grades school group tests passed')
