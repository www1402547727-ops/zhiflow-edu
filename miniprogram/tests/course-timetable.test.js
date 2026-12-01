const assert = require('assert')
const fs = require('fs')
const path = require('path')

const {
  buildCourseTimetable,
  clampPinchScale,
  touchDistance,
  pinchScale,
  pinchScrollLeft
} = require('../utils/course-timetable')

const DAYS = [
  ['2026-11-09', '周一'],
  ['2026-11-10', '周二'],
  ['2026-11-11', '周三'],
  ['2026-11-12', '周四'],
  ['2026-11-13', '周五'],
  ['2026-11-14', '周六'],
  ['2026-11-15', '周日']
].map(([date, weekday], index) => ({
  date,
  weekday,
  day: Number(date.slice(8, 10)),
  is_today: index === 4
}))

function course(id, date, start, end, extra) {
  return {
    id,
    plan_date: date,
    start,
    end,
    status: '待上课',
    subject: '数学',
    target_type_label: '班课',
    location: '审核假数据教室',
    ...(extra || {})
  }
}

function build(courses, mode) {
  return buildCourseTimetable({
    days: DAYS,
    courses: courses || [],
    mode: mode || 'overview',
    viewportWidthPt: 375,
    rpxPerPt: 2
  })
}

function summary(name, courses, assertions) {
  const grid = build(courses)
  const metrics = grid.metrics
  console.log(
    [
      name,
      '列宽=' + metrics.columnWidthsPt.join('/') + 'pt',
      '每小时=' + metrics.hourHeightPt + 'pt',
      '总高度=' + metrics.totalHeightPt + 'pt',
      '空档=' + metrics.compressedGapCount
    ].join(' | ')
  )
  assert.strictEqual(grid.columns.length, 7)
  assert(
    Math.abs(metrics.totalWidthPt - 343) < 0.2,
    name + ' 概览总宽度应适配 375pt 屏幕'
  )
  if (assertions) assertions(grid)
  return grid
}

const empty = summary('整周没课', [])
assert.strictEqual(empty.blocks.length, 0)
assert.strictEqual(empty.metrics.totalHeightPt, 0)

const oneDay = summary('只有一天有课', [
  course('one-day', '2026-11-09', '09:00', '10:30')
])
assert.strictEqual(oneDay.metrics.columnWeights[0], 1)
assert.strictEqual(oneDay.metrics.columnWeights[1], 0.4)
assert.strictEqual(oneDay.blocks[0].showText, true)

const currentWeek = summary('周六排满、周一晚上有课', [
  course('mon-night', '2026-11-09', '19:00', '20:30'),
  course('sat-1', '2026-11-14', '08:00', '10:00'),
  course('sat-2', '2026-11-14', '10:00', '12:00'),
  course('sat-3', '2026-11-14', '13:00', '15:00'),
  course('sat-4', '2026-11-14', '15:00', '17:00'),
  course('sat-5', '2026-11-14', '18:00', '20:00')
])
assert(empty.metrics.columnWeights.every((weight) => weight === 0.4))
assert(currentWeek.metrics.totalHeightPt <= 360)

const fullWeek = summary(
  '七天排满',
  DAYS.map((day, index) => course('full-' + index, day.date, '08:00', '21:00'))
)
assert(fullWeek.metrics.columnWidthsPt.every((width) => width < 48))
assert(fullWeek.blocks.every((block) => block.showText === false))
assert.strictEqual(fullWeek.metrics.totalHeightPt, 360)

const overlap = summary('同一天两节课重叠', [
  course('overlap-a', '2026-11-11', '14:00', '16:00'),
  course('overlap-b', '2026-11-11', '15:00', '17:00')
])
assert.strictEqual(overlap.metrics.columnWeights[2], 1.6)
assert.strictEqual(
  overlap.blocks.filter((block) => block.width > 0).length,
  2
)

const shortLesson = summary('30分钟短课', [
  course('short', '2026-11-12', '10:00', '10:30')
])
assert(shortLesson.metrics.hourHeightPt > 0)
assert(shortLesson.blocks[0].showText)

const longLesson = summary('三小时长课', [
  course('long', '2026-11-12', '14:00', '17:00')
])
assert.strictEqual(longLesson.metrics.hourHeightPt, 24)

const edgeTimes = summary('很早和很晚的课', [
  course('early', '2026-11-13', '06:30', '07:30'),
  course('late', '2026-11-13', '21:30', '22:30')
])
assert(edgeTimes.rows.some((row) => row.isGap))
assert(edgeTimes.rows[0].label.indexOf('06:30') === 0)
assert(
  edgeTimes.rows[edgeTimes.rows.length - 1].end === 22 * 60 + 30
)

summary('只有周末有课', [
  course('weekend-sat', '2026-11-14', '09:00', '11:00'),
  course('weekend-sun', '2026-11-15', '15:00', '17:00')
])

const detail = build(
  [course('detail', '2026-11-14', '09:00', '10:30')],
  'detail'
)
console.log(
  [
    '详细模式',
    '列宽=' + detail.metrics.columnWidthsPt.join('/') + 'pt',
    '每小时=' + detail.metrics.hourHeightPt + 'pt',
    '总高度=' + detail.metrics.totalHeightPt + 'pt',
    '横向滚动=' + detail.horizontal
  ].join(' | ')
)
assert.strictEqual(detail.horizontal, true)
assert.strictEqual(detail.blocks[0].showDetail, true)
assert.strictEqual(clampPinchScale(0.5), 1)
assert.strictEqual(clampPinchScale(2.5), 2.1)
assert.strictEqual(clampPinchScale(1.6), 1.6)
assert.strictEqual(
  touchDistance([
    { clientX: 0, clientY: 0 },
    { clientX: 3, clientY: 4 }
  ]),
  5
)
assert.strictEqual(pinchScale(1, 100, 150), 1.5)
assert.strictEqual(pinchScale(2, 100, 200), 2.1)
assert.strictEqual(
  Number(
    pinchScrollLeft({
      startScale: 1,
      nextScale: 1.5,
      startScrollLeft: 100,
      focalX: 200,
      contentWidth: 1000,
      viewportWidth: 375
    }).toFixed(1)
  ),
  250
)

const coursesPage = fs.readFileSync(
  path.join(__dirname, '..', 'pages', 'courses', 'courses.wxml'),
  'utf8'
)
assert(coursesPage.indexOf('movable-view') < 0, '不应继续使用 movable-view')
assert(
  coursesPage.indexOf('bindtouchstart="handleTimetableTouchStart"') >= 0,
  '详细模式应支持双指缩放开始事件'
)
assert(
  coursesPage.indexOf('bindtouchmove="handleTimetableTouchMove"') >= 0,
  '详细模式应支持双指连续缩放手势'
)
assert(
  coursesPage.indexOf('scroll-x="{{weekGrid.horizontal}}"') >= 0,
  '课表应只开启横向 scroll-view'
)
assert(
  coursesPage.indexOf('scroll-y') < 0,
  '课表不应开启纵向 scroll-view'
)
assert(
  coursesPage.indexOf("groups.length && (scope !== 'week' || activeDate)") < 0,
  '周视图默认不应隐藏课程列表'
)
assert(
  coursesPage.indexOf('isTeacher && !isDemo && course.can_complete') >= 0,
  '演示模式应隐藏写操作'
)

console.log('course-timetable layout tests passed')
