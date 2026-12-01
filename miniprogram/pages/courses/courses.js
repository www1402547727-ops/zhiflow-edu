const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const courseTimetable = require('../../utils/course-timetable')
const format = require('../../utils/format')
const tabbar = require('../../utils/tabbar')

const ACTIVE_STATUSES = ['待上课', '已上课']

function subjectClass(subject) {
  const text = String(subject || '')
  if (text.indexOf('数学') >= 0) return 'subject-math'
  if (text.indexOf('物理') >= 0) return 'subject-physics'
  if (text.indexOf('英语') >= 0) return 'subject-english'
  if (text.indexOf('语文') >= 0) return 'subject-chinese'
  if (text.indexOf('化学') >= 0) return 'subject-chemistry'
  if (text.indexOf('生物') >= 0) return 'subject-biology'
  return 'subject-other'
}

function feedbackAction(course) {
  const status = String(course.feedback_status || 'none')
  if (status === 'published') {
    return {
      feedbackActionLabel: '查看反馈',
      feedbackActionClass: 'feedback-action--published'
    }
  }
  if (status === 'draft') {
    return {
      feedbackActionLabel: '继续编辑',
      feedbackActionClass: 'feedback-action--draft'
    }
  }
  return {
    feedbackActionLabel: '写课堂反馈',
    feedbackActionClass: ''
  }
}

Page({
  behaviors: [pageShare],
  data: {
    scopes: [
      { key: 'today', label: '今天' },
      { key: 'week', label: '本周' },
      { key: 'month', label: '本月' }
    ],
    scope: 'week',
    anchor: format.localDate(),
    range: { label: '', days: [] },
    courses: [],
    allCourses: [],
    rawCourses: [],
    guardianTeachers: [],
    teacherFilter: 'all',
    groups: [],
    completedCount: 0,
    activeDate: '',
    activeDateLabel: '',
    activeWeekDayId: '',
    switchingScope: false,
    timetableViewMode: 'overview',
    timetableScale: 1,
    timetableScaleText: '1.0×',
    timetablePinching: false,
    timetableScrollLeft: 0,
    timetableCanvasWidthRpx: 0,
    timetableCanvasHeightRpx: 0,
    weekGrid: {
      days: [],
      columns: [],
      rows: [],
      blocks: [],
      width: 0,
      totalWidth: 0,
      totalHeight: 0,
      bodyHeight: 0,
      axisWidth: 0,
      headHeight: 0
    },
    monthGrid: { title: '', weekdays: [], weeks: [] },
    todayStats: { total: 0, done: 0, pending: 0, oneToOne: 0 },
    isTeacher: false,
    isGuardian: false,
    isDemo: false
  },

  onShow() {
    tabbar.select(this, 1)
    const app = getApp()
    if (!app.globalData.token) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const user = app.globalData.user || {}
    this.setData({
      isTeacher: user.role === 'teacher',
      isGuardian:
        user.role === 'student' &&
        user.login_method === 'wechat_guardian',
      isDemo: Boolean(user.demo_mode)
    })
    this.load()
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    try {
      const data = await api.get(
        '/api/courses?scope=' +
          encodeURIComponent(this.data.scope) +
          '&date=' +
          encodeURIComponent(this.data.anchor)
      )
      const rawCourses = (data.courses || []).map((item) => ({
        ...item,
        statusClass: format.statusClass(item.status),
        subjectClass: subjectClass(item.subject),
        ...feedbackAction(item)
      }))
      const guardianTeachers =
        typeof api.getGuardianTeachers === 'function'
          ? api.getGuardianTeachers(getApp().globalData.user)
          : []
      const activeTeacherFilter =
        this.data.teacherFilter !== 'all' &&
        guardianTeachers.some(
          (t) => t.key === this.data.teacherFilter && !t.hidden
        )
          ? this.data.teacherFilter
          : 'all'
      const allCourses =
        activeTeacherFilter === 'all'
          ? rawCourses
          : rawCourses.filter((c) => c.teacher_key === activeTeacherFilter)
      const validDates = new Set((data.range.days || []).map((item) => item.date))
      const activeDate = validDates.has(this.data.activeDate) ? this.data.activeDate : ''
      const range = {
        ...(data.range || {}),
        days: ((data.range && data.range.days) || []).map((day) => ({
          ...day,
          count: allCourses.filter((c) => c.plan_date === day.date).length
        }))
      }
      const weekGrid = this.buildWeekGrid(
        range,
        allCourses,
        this.data.timetableViewMode
      )
      this.clearTimetablePinch()
      this._timetableScrollLeft = 0
      this.setData({
        range,
        rawCourses,
        allCourses,
        guardianTeachers,
        teacherFilter: activeTeacherFilter,
        completedCount: allCourses.filter((item) => item.status === '已上课').length,
        activeDate,
        switchingScope: false,
        weekGrid,
        ...this.buildTimetableCanvasState(weekGrid, 1, 0),
        monthGrid: this.buildMonthGrid(this.data.anchor, allCourses, activeDate),
        todayStats: this.buildTodayStats(allCourses)
      })
      this._weekRange = range
      this._weekCourses = allCourses
      this.applyFilter()
      if (weekGrid.isDetail) {
        wx.nextTick(() => this.measureTimetableScroll())
      }
    } catch (error) {
      this.setData({ switchingScope: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  buildWeekGrid(range, courses, mode) {
    const windowInfo = wx.getWindowInfo
      ? wx.getWindowInfo()
      : wx.getSystemInfoSync()
    const viewportWidthPt = Number(windowInfo.windowWidth || 375)
    const timetableCourses = courses
      .filter((course) => ACTIVE_STATUSES.indexOf(course.status) >= 0)
      .map((course) => ({
        ...course,
        subjectClass: course.subjectClass || subjectClass(course.subject),
        location: this.data.isGuardian ? '' : course.location || ''
      }))
    return courseTimetable.buildCourseTimetable({
      days: range.days || [],
      courses: timetableCourses,
      mode: mode || 'overview',
      viewportWidthPt,
      rpxPerPt: 750 / viewportWidthPt
    })
  },

  buildTimetableCanvasState(grid, scale, scrollLeft) {
    const safeScale = courseTimetable.clampPinchScale(scale)
    return {
      timetableScale: safeScale,
      timetableScaleText: safeScale.toFixed(1) + '×',
      timetableScrollLeft: Math.max(0, Number(scrollLeft) || 0),
      timetableCanvasWidthRpx: Number(
        (Number(grid.totalWidthRpx || 0) * safeScale).toFixed(2)
      ),
      timetableCanvasHeightRpx: Number(
        (Number(grid.totalHeightRpx || 0) * safeScale).toFixed(2)
      )
    }
  },

  clearTimetablePinch() {
    this._timetablePinch = null
    this._pendingTimetableScale = 0
    if (this._timetableScaleTimer) {
      clearTimeout(this._timetableScaleTimer)
      this._timetableScaleTimer = null
    }
    if (this.data.timetablePinching) {
      this.setData({ timetablePinching: false })
    }
  },

  measureTimetableScroll() {
    if (!this.data.weekGrid.isDetail) return
    wx.createSelectorQuery()
      .select('.timetable-scroll--detail')
      .boundingClientRect((rect) => {
        if (!rect) return
        this._timetableScrollRect = rect
        this._timetableViewportWidth = rect.width
      })
      .exec()
  },

  handleTimetableScroll(event) {
    this._timetableScrollLeft = Number(event.detail.scrollLeft || 0)
  },

  handleTimetableTouchStart(event) {
    if (!this.data.weekGrid.isDetail) return
    const touches = event.touches || []
    if (touches.length < 2) {
      this._timetablePinch = null
      return
    }
    const distance = courseTimetable.touchDistance(touches)
    if (!distance) return
    const midpointX = (Number(touches[0].clientX) + Number(touches[1].clientX)) / 2
    const rect = this._timetableScrollRect
    const rectLeft = Number(rect && rect.left) || 0
    const windowInfo = wx.getWindowInfo
      ? wx.getWindowInfo()
      : wx.getSystemInfoSync()
    const viewportWidth =
      Number(rect && rect.width) ||
      Number(this._timetableViewportWidth) ||
      Number(windowInfo.windowWidth) ||
      1
    const focalX = Math.max(
      0,
      Math.min(viewportWidth, midpointX - rectLeft)
    )
    this._timetablePinch = {
      startScale: this.data.timetableScale,
      startDistance: distance,
      startScrollLeft: this._timetableScrollLeft || 0,
      focalX,
      lastScale: this.data.timetableScale
    }
    if (!this.data.timetablePinching) {
      this.setData({ timetablePinching: true })
    }
    if (!rect) this.measureTimetableScroll()
  },

  handleTimetableTouchMove(event) {
    if (!this.data.weekGrid.isDetail) return
    const touches = event.touches || []
    const pinch = this._timetablePinch
    if (!pinch || touches.length < 2) return
    const distance = courseTimetable.touchDistance(touches)
    if (!distance) return
    const nextScale = courseTimetable.pinchScale(
      pinch.startScale,
      pinch.startDistance,
      distance
    )
    pinch.lastScale = nextScale
    this._pendingTimetableScale = nextScale
    if (this._timetableScaleTimer) return
    this._timetableScaleTimer = setTimeout(() => {
      this._timetableScaleTimer = null
      const scale = this._pendingTimetableScale
      if (!scale || !this._timetablePinch) return
      this.setData({
        timetableScale: scale,
        timetableScaleText: scale.toFixed(1) + '×'
      })
    }, 16)
  },

  handleTimetableTouchEnd(event) {
    if (!this.data.weekGrid.isDetail) return
    const touches = event.touches || []
    if (touches.length >= 2) return
    const pinch = this._timetablePinch
    if (!pinch) return
    const nextScale = courseTimetable.clampPinchScale(pinch.lastScale)
    const windowInfo = wx.getWindowInfo
      ? wx.getWindowInfo()
      : wx.getSystemInfoSync()
    const windowWidth = Number(windowInfo.windowWidth || 375)
    const contentWidth =
      Number(this.data.weekGrid.totalWidthRpx || 0) * (windowWidth / 750)
    const viewportWidth =
      Number(this._timetableScrollRect && this._timetableScrollRect.width) ||
      Number(this._timetableViewportWidth) ||
      windowWidth
    const scrollLeft = courseTimetable.pinchScrollLeft({
      startScale: pinch.startScale,
      nextScale,
      startScrollLeft: pinch.startScrollLeft,
      focalX: pinch.focalX,
      contentWidth,
      viewportWidth
    })
    this._timetableScrollLeft = scrollLeft
    this.setData(
      this.buildTimetableCanvasState(
        this.data.weekGrid,
        nextScale,
        scrollLeft
      )
    )
    this.clearTimetablePinch()
  },

  resetTimetableZoom() {
    if (!this.data.weekGrid.isDetail || this.data.timetableScale === 1) return
    if (wx.vibrateShort) {
      wx.vibrateShort({ type: 'light' })
    }
    this.clearTimetablePinch()
    this._timetableScrollLeft = 0
    this.setData(
      this.buildTimetableCanvasState(this.data.weekGrid, 1, 0)
    )
  },

  toggleTimetableMode() {
    const mode =
      this.data.timetableViewMode === 'overview' ? 'detail' : 'overview'
    const weekGrid = this.buildWeekGrid(
      this._weekRange || this.data.range,
      this._weekCourses || this.data.allCourses,
      mode
    )
    this.clearTimetablePinch()
    this._timetableScrollLeft = 0
    this.setData({
      timetableViewMode: mode,
      weekGrid,
      ...this.buildTimetableCanvasState(weekGrid, 1, 0)
    })
    if (mode === 'detail') {
      wx.nextTick(() => this.measureTimetableScroll())
    }
  },

  buildMonthGrid(anchor, courses, activeDate) {
    const base = new Date(String(anchor || format.localDate()) + 'T12:00:00')
    const year = base.getFullYear()
    const month = base.getMonth()
    const first = new Date(year, month, 1, 12)
    const offset = (first.getDay() + 6) % 7
    const gridStart = new Date(year, month, 1 - offset, 12)
    const weeks = []
    for (let weekIndex = 0; weekIndex < 6; weekIndex += 1) {
      const days = []
      for (let dayIndex = 0; dayIndex < 7; dayIndex += 1) {
        const current = new Date(gridStart)
        current.setDate(gridStart.getDate() + weekIndex * 7 + dayIndex)
        const date = format.localDate(current)
        const dayCourses = courses.filter((course) => course.plan_date === date)
        days.push({
          date,
          day: current.getDate(),
          inMonth: current.getMonth() === month,
          isToday: date === format.localDate(),
          active: date === activeDate,
          count: dayCourses.length,
          doneCount: dayCourses.filter((course) => course.status === '已上课').length
        })
      }
      weeks.push({ key: days[0].date, days })
    }
    return {
      title: year + '年' + (month + 1) + '月',
      weekdays: ['一', '二', '三', '四', '五', '六', '日'],
      weeks
    }
  },

  buildTodayStats(courses) {
    const active = courses.filter((course) => ACTIVE_STATUSES.indexOf(course.status) >= 0)
    return {
      total: active.length,
      done: active.filter((course) => course.status === '已上课').length,
      pending: active.filter((course) => course.status === '待上课').length,
      oneToOne: courses.filter((course) => course.target_type === '一对一').length
    }
  },

  applyFilter(overrideAllCourses, overrideActiveDate) {
    const activeDate =
      overrideActiveDate !== undefined
        ? overrideActiveDate
        : this.data.activeDate
    const sourceCourses = Array.isArray(overrideAllCourses)
      ? overrideAllCourses
      : this.data.allCourses
    const courses = activeDate
      ? sourceCourses.filter((item) => item.plan_date === activeDate)
      : sourceCourses
    const groupsMap = {}
    courses.forEach((course) => {
      if (!groupsMap[course.plan_date]) {
        groupsMap[course.plan_date] = {
          date: course.plan_date,
          label: course.date_label,
          is_today: course.plan_date === format.localDate(),
          courses: []
        }
      }
      groupsMap[course.plan_date].courses.push(course)
    })
    const groups = Object.keys(groupsMap)
      .sort()
      .map((key) => groupsMap[key])
    const activeDay = (this.data.range.days || []).find((item) => item.date === activeDate)
    this.setData({
      courses,
      groups,
      activeDateLabel: activeDay
        ? activeDay.weekday + ' ' + Number(activeDay.date.slice(5, 7)) + '/' + activeDay.day
        : format.displayDate(activeDate),
      monthGrid: this.buildMonthGrid(this.data.anchor, sourceCourses, activeDate)
    })
  },

  changeScope(event) {
    const scope = event.currentTarget.dataset.key
    if (!scope || scope === this.data.scope) return
    this.setData({
      scope,
      activeDate: '',
      activeWeekDayId: '',
      switchingScope: true,
      timetableViewMode: 'overview'
    })
    this.load()
  },

  selectDay(event) {
    const date = event.currentTarget.dataset.date
    const index = Number(event.currentTarget.dataset.index)
    const nextDate = this.data.activeDate === date ? '' : date
    const scrollIndex = Math.max(0, index - 2)
    this.setData({
      activeDate: nextDate,
      activeWeekDayId: nextDate && Number.isFinite(index) ? 'weekday-' + scrollIndex : ''
    })
    this.applyFilter()
  },

  selectMonthDay(event) {
    const date = event.currentTarget.dataset.date
    this.setData({ activeDate: this.data.activeDate === date ? '' : date })
    this.applyFilter()
  },

  clearDay() {
    this.setData({ activeDate: '' })
    this.applyFilter()
  },

  changeTeacherFilter(event) {
    const key = event.currentTarget.dataset.key || 'all'
    if (key === this.data.teacherFilter) return
    const rawCourses = this.data.rawCourses || []
    const allCourses =
      key === 'all'
        ? rawCourses
        : rawCourses.filter((c) => c.teacher_key === key)
    const range = {
      ...(this.data.range || {}),
      days: ((this.data.range && this.data.range.days) || []).map((day) => ({
        ...day,
        count: allCourses.filter((c) => c.plan_date === day.date).length
      }))
    }
    const weekGrid = this.buildWeekGrid(
      range,
      allCourses,
      this.data.timetableViewMode
    )
    this._weekRange = range
    this._weekCourses = allCourses
    this.setData({
      teacherFilter: key,
      range,
      allCourses,
      completedCount: allCourses.filter((item) => item.status === '已上课').length,
      weekGrid,
      ...this.buildTimetableCanvasState(weekGrid, 1, 0),
      monthGrid: this.buildMonthGrid(this.data.anchor, allCourses, this.data.activeDate),
      todayStats: this.buildTodayStats(allCourses)
    })
    this.applyFilter(allCourses, this.data.activeDate)
  },

  pickDate(event) {
    this.setData({
      anchor: event.detail.value,
      activeDate: '',
      timetableViewMode: 'overview'
    })
    this.load()
  },

  shiftDate(days) {
    const current = new Date(this.data.anchor + 'T12:00:00')
    current.setDate(current.getDate() + days)
    this.setData({
      anchor: format.localDate(current),
      activeDate: '',
      timetableViewMode: 'overview'
    })
    this.load()
  },

  previousRange() {
    if (this.data.scope === 'month') {
      this.shiftMonth(-1)
      return
    }
    this.shiftDate(this.data.scope === 'week' ? -7 : -1)
  },

  nextRange() {
    if (this.data.scope === 'month') {
      this.shiftMonth(1)
      return
    }
    this.shiftDate(this.data.scope === 'week' ? 7 : 1)
  },

  shiftMonth(direction) {
    const current = new Date(this.data.anchor + 'T12:00:00')
    current.setDate(1)
    current.setMonth(current.getMonth() + direction)
    this.setData({
      anchor: format.localDate(current),
      activeDate: '',
      timetableViewMode: 'overview'
    })
    this.load()
  },

  openCourse(event) {
    const id = event.currentTarget.dataset.id
    const demoFeedbackId = Number(event.currentTarget.dataset.demoFeedbackId || 0)
    if (this.data.isTeacher) {
      if (this.data.isDemo) return
      wx.navigateTo({
        url: '/pages/course-edit/course-edit?id=' + id
      })
      return
    }
    if (
      this.data.isGuardian &&
      event.currentTarget.dataset.feedbackStatus === 'published'
    ) {
      if (this.data.isDemo && demoFeedbackId) {
        wx.navigateTo({
          url: '/pages/feedback-detail/feedback-detail?demo=1&feedbackId=' + demoFeedbackId
        })
        return
      }
      wx.navigateTo({
        url: '/pages/feedback-detail/feedback-detail?courseId=' + id
      })
    }
  },

  openFeedback(event) {
    if (this.data.isDemo) return
    wx.navigateTo({
      url:
        '/pages/feedback-edit/feedback-edit?courseId=' +
        event.currentTarget.dataset.id
    })
  },

  openFeedbackDetail(event) {
    const demoFeedbackId = Number(event.currentTarget.dataset.demoFeedbackId || 0)
    if (this.data.isDemo && demoFeedbackId) {
      wx.navigateTo({
        url: '/pages/feedback-detail/feedback-detail?demo=1&feedbackId=' + demoFeedbackId
      })
      return
    }
    wx.navigateTo({
      url:
        '/pages/feedback-detail/feedback-detail?courseId=' +
        event.currentTarget.dataset.id
    })
  },

  addCourse() {
    if (this.data.isDemo) return
    wx.navigateTo({
      url: '/pages/course-edit/course-edit?date=' + encodeURIComponent(this.data.anchor)
    })
  },

  completeCourse(event) {
    if (this.data.isDemo) return
    const id = event.currentTarget.dataset.id
    wx.showModal({
      title: '确认已上课',
      content:
        '确认后将记录本节课时；按次结算的一对一会同时生成一笔待收款。重复确认不会重复计算。',
      confirmText: '确认完成',
      confirmColor: '#0f6b58',
      success: async (result) => {
        if (!result.confirm) return
        try {
          const data = await api.post('/api/courses/' + id + '/complete')
          if (!data.already_completed && wx.vibrateShort) {
            wx.vibrateShort({ type: 'light' })
          }
          wx.showToast({
            title: data.already_completed ? '已经确认过了' : '已完成',
            icon: 'none'
          })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '操作失败', icon: 'none' })
        }
      }
    })
  }
})
