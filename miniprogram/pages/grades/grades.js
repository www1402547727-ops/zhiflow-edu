const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const countUp = require('../../utils/count-up')
const tabbar = require('../../utils/tabbar')

function formatNumber(value, places) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '—'
  const digits = Math.max(0, Math.min(2, Number(places) || 0))
  return number.toFixed(digits).replace(/\.0+$/, '')
}

function formatRate(value) {
  return formatNumber(value, 1) + '%'
}

function wrongQuestionCount(value) {
  const text = String(value || '').trim()
  if (!text) return 0
  return text.split(/[,，、;\s]+/).filter(Boolean).length
}

function schoolKey(value) {
  return String(value || '').trim() || '未设置学校'
}

function currentAcademicYear(now) {
  const d = now || new Date()
  const year = d.getFullYear()
  const month = d.getMonth() + 1
  return month >= 9 ? year : year - 1
}

function academicYearFromExam(item) {
  const rawYear = item && item.academic_year
  if (
    rawYear !== null &&
    rawYear !== undefined &&
    rawYear !== '' &&
    Number.isFinite(Number(rawYear))
  ) {
    return Number(rawYear)
  }
  const text = String((item && item.exam_date) || '').trim().slice(0, 10)
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text)
  if (!match) return null
  const year = Number(match[1])
  const month = Number(match[2])
  if (!Number.isFinite(year) || !Number.isFinite(month)) return null
  return month >= 9 ? year : year - 1
}

function academicYearKeyFromExam(item) {
  const year = academicYearFromExam(item)
  return year === null ? 'unknown' : String(year)
}

function academicYearLabel(year) {
  if (year === null || year === undefined || year === 'unknown') {
    return '未填日期'
  }
  const y = Number(year)
  return y + '-' + (y + 1) + '学年'
}

function normalizedGrade(value) {
  return String(value || '').trim() || '未设置年级'
}

function normalizedSubject(value) {
  return String(value || '').trim() || '未设置学科'
}

function gradeRank(value) {
  const grade = normalizedGrade(value)
    .replace(/\s+/g, '')
    .replace(/^小学/, '')
    .replace(/^初中/, '初')
    .replace(/^高中/, '高')
  const ranks = {
    一年级: 1,
    二年级: 2,
    三年级: 3,
    四年级: 4,
    五年级: 5,
    六年级: 6,
    初一: 7,
    七年级: 7,
    初二: 8,
    八年级: 8,
    初三: 9,
    九年级: 9,
    高一: 10,
    高二: 11,
    高三: 12
  }
  if (grade === '未设置年级') return 999
  return Object.prototype.hasOwnProperty.call(ranks, grade) ? ranks[grade] : 100
}

function subjectRank(value) {
  const subject = normalizedSubject(value)
  const ranks = {
    语文: 1,
    数学: 2,
    英语: 3,
    物理: 4,
    化学: 5,
    生物: 6,
    政治: 7,
    道德与法治: 7,
    历史: 8,
    地理: 9,
    科学: 10,
    信息技术: 11
  }
  if (subject === '未设置学科') return 999
  return Object.prototype.hasOwnProperty.call(ranks, subject)
    ? ranks[subject]
    : 100
}

function latestGroup(groups) {
  return groups.reduce((latest, group) => {
    if (!latest) return group
    const current = group.items[0] || {}
    const previous = latest.items[0] || {}
    const dateOrder = String(current.exam_date || '').localeCompare(
      String(previous.exam_date || '')
    )
    if (dateOrder > 0) return group
    if (dateOrder < 0) return latest
    return Number(current.exam_id || 0) > Number(previous.exam_id || 0)
      ? group
      : latest
  }, null)
}

function subjectGroupsExpanded(groups) {
  return groups.length > 0 && groups.every((group) => group.expanded)
}

function gradeGroupsExpanded(groups) {
  return (
    groups.length > 0 &&
    groups.every(
      (group) =>
        group.expanded && subjectGroupsExpanded(group.subjectGroups || [])
    )
  )
}

function schoolGroupsExpanded(groups) {
  return (
    groups.length > 0 &&
    groups.every(
      (group) =>
        group.expanded && gradeGroupsExpanded(group.gradeGroups || [])
    )
  )
}

function groupedExamTitle(item) {
  const category = String(item.category || '').trim()
  if (category) return category
  return String(item.name || '').trim() || '未命名考试'
}

function normalizedCategory(value) {
  return String(value || '').trim() || '未分类'
}

function categoryRank(value) {
  const cat = normalizedCategory(value)
  if (/期末/.test(cat)) return 1
  if (/期中/.test(cat)) return 2
  if (/模拟|模考|一模|二模|三模|联考|统考|中考|高考|会考|摸底/.test(cat)) return 3
  if (/月考/.test(cat)) return 4
  if (/单元/.test(cat)) return 5
  if (/周测/.test(cat)) return 6
  if (/小测|随堂/.test(cat)) return 7
  if (cat === '未分类') return 99
  return 50
}

const MAJOR_EXAM_RE = /期中|期末|月考|联考|统考|模拟|模考|一模|二模|三模|中考|高考|会考|摸底|大考/

function isMajorExam(item) {
  const category = String((item && item.category) || '').trim()
  const target = category || String((item && item.name) || '').trim()
  return MAJOR_EXAM_RE.test(target)
}

function displayExamTitle(item) {
  const rawName = String((item && item.name) || '').trim()
  const category = String((item && item.category) || '').trim()
  if (!rawName) return category || '未命名考试'
  const redundant = new Set(
    [item.exam_date, item.school, item.grade, item.subject]
      .map((v) => String(v || '').trim())
      .filter(Boolean)
  )
  const parts = rawName
    .split(/\s*·\s*/)
    .map((p) => p.trim())
    .filter((p) => p && !redundant.has(p))
  const stripped = parts.join(' · ')
  return stripped || category || rawName || '未命名考试'
}

function decorateExamForDisplay(item) {
  const recordedCount = Math.max(0, Number(item.recorded_count || 0))
  const expectedCount = Math.max(0, Number(item.expected_count || 0))
  const isComplete =
    expectedCount > 0 ? recordedCount >= expectedCount : recordedCount > 0
  const progressPercent =
    expectedCount > 0
      ? Math.min(100, Math.round((recordedCount / expectedCount) * 100))
      : recordedCount > 0
        ? 100
        : 0
  let progressText = '已录 ' + recordedCount + ' 人'
  if (expectedCount > 0) {
    if (recordedCount >= expectedCount) {
      progressText = '已录完 ' + recordedCount + '/' + expectedCount
    } else if (recordedCount > 0) {
      progressText = '待补录 ' + recordedCount + '/' + expectedCount
    } else {
      progressText = '未录分 0/' + expectedCount
    }
  }
  const avgNum = Number(item.average)
  const hasAverage =
    item.average !== null &&
    item.average !== undefined &&
    item.average !== '' &&
    Number.isFinite(avgNum)
  const averageNumberText = hasAverage
    ? formatNumber(avgNum, Number.isInteger(avgNum) ? 0 : 1)
    : '—'
  const gradeLabel = normalizedGrade(item.grade)
  const subjectLabel = normalizedSubject(item.subject)
  const categoryRaw = String(item.category || '').trim()
  const categoryLabel = normalizedCategory(item.category)
  const hasCategory = Boolean(categoryRaw)
  const major = isMajorExam(item)
  const displayTitle = displayExamTitle(item)
  const showCategoryTag =
    hasCategory &&
    displayTitle !== categoryRaw &&
    !displayTitle.startsWith(categoryRaw)
  const badgeParts = []
  if (gradeLabel && gradeLabel !== '未设置年级') badgeParts.push(gradeLabel)
  if (subjectLabel && subjectLabel !== '未设置学科') badgeParts.push(subjectLabel)
  return {
    ...item,
    grouped_title: item.grouped_title || groupedExamTitle(item),
    recordedCount,
    expectedCount,
    isComplete,
    progressPercent,
    progressText,
    hasAverage,
    averageNumberText,
    subjectLabel,
    gradeLabel,
    categoryLabel,
    hasCategory,
    isMajorExam: major,
    displayTitle,
    showCategoryTag,
    badgeText: badgeParts.join(' · ') || '综合'
  }
}

Page({
  behaviors: [pageShare],
  data: {
    loading: true,
    items: [],
    visibleItems: [],
    academicYearTabs: [],
    activeAcademicYear: '',
    showAcademicYearBar: false,
    activeAcademicYearArchived: false,
    schoolGroups: [],
    activeSchoolKey: '',
    activeSubjectKey: '',
    activeGradeFilter: '全部',
    activeCategoryFilter: '全部',
    activeCategoryTabs: [],
    activeStageMeta: null,
    showSchoolDrawer: false,
    activeSchoolGroup: null,
    activeSchoolExams: [],
    allSchoolsExpanded: false,
    latestGrade: null,
    latestScoreDisplay: 0,
    latestRateDisplay: 0,
    subjects: ['全部'],
    subjectFilter: '全部',
    isTeacher: false,
    isGuardian: false,
    isDemo: false,
    mode: 'exams',
    students: [],
    studentNames: [],
    studentIndex: -1,
    selectedStudent: null,
    studentGrades: [],
    studentStats: {
      recordedCount: 0,
      latestText: '—',
      averageRateText: '—'
    },
    studentLoading: false,
    classes: [],
    classNames: [],
    classIndex: -1,
    selectedClass: null,
    classGrades: [],
    classStats: {
      memberCount: 0,
      recordedCount: 0,
      latestText: '—',
      averageRateText: '—'
    },
    classLoading: false,
    studentChartStats: {
      recordedCount: 0,
      latestText: '—',
      averageRateText: '—',
      bestRateText: '—'
    }
  },

  onShow() {
    tabbar.select(this, 2)
    const app = getApp()
    if (!app.globalData.token) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const user = app.globalData.user || {}
    const isTeacher = user.role === 'teacher'
    const isGuardian =
      user.role === 'student' && user.login_method === 'wechat_guardian'
    this.setData({
      isTeacher,
      isGuardian,
      isDemo: Boolean(user.demo_mode)
    })
    wx.setNavigationBarTitle({ title: isTeacher ? '考试成绩' : '我的成绩' })
    this.load()
  },

  onUnload() {
    countUp.stopAll(this)
  },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    if (!this.data.items.length && !this.data.loading) {
      this.setData({ loading: true })
    }
    try {
      const requests = [api.get('/api/grades')]
      if (this.data.isTeacher) {
        requests.push(api.get('/api/students?status=' + encodeURIComponent('全部')))
      }
      const [data, studentData] = await Promise.all(requests)
      const items = (data.items || [])
        .map((item) => {
          const parts = String(item.exam_date || '').split('-')
          const score = Number(item.score)
          const fullScore = Number(item.full_score || 0)
          const hasScore =
            item.score !== null &&
            item.score !== undefined &&
            Number.isFinite(score) &&
            fullScore > 0
          const rateValue = hasScore ? (score / fullScore) * 100 : null
          return {
            ...item,
            month: parts.length === 3 ? Number(parts[1]) + '月' : '',
            day: parts.length === 3 ? parts[2] : '—',
            has_score: hasScore,
            score_value: hasScore ? score : null,
            score_text: hasScore
              ? formatNumber(score, Number.isInteger(score) ? 0 : 1)
              : item.status || '未录入',
            full_score_text: formatNumber(fullScore, Number.isInteger(fullScore) ? 0 : 1),
            rate_value: rateValue,
            rate_text: hasScore ? formatRate(rateValue) : '—',
            averageText:
              item.average === null || item.average === undefined
                ? '—'
                : Number(item.average) + '分',
            grouped_title: groupedExamTitle(item)
          }
        })
        .sort((a, b) => {
          const dateOrder = String(b.exam_date || '').localeCompare(
            String(a.exam_date || '')
          )
          return dateOrder || Number(b.exam_id || 0) - Number(a.exam_id || 0)
        })
      const subjects = [
        '全部',
        ...Array.from(
          new Set(items.map((item) => item.subject).filter(Boolean))
        )
      ]
      const students = this.data.isTeacher ? studentData.items || [] : []
      const classes = this.data.isTeacher ? studentData.classes || [] : []
      const selectedStudent = this.data.selectedStudent
      const studentIndex = selectedStudent
        ? students.findIndex((item) => Number(item.id) === Number(selectedStudent.id))
        : -1
      const selectedClass = this.data.selectedClass
      const classIndex = selectedClass
        ? classes.findIndex((item) => Number(item.id) === Number(selectedClass.id))
        : -1
      this.setData({
        loading: false,
        items,
        subjects,
        students,
        studentNames: students.map((item) =>
          [item.name, item.grade, item.classes].filter(Boolean).join(' · ')
        ),
        studentIndex,
        classes,
        classNames: classes.map((item) =>
          [item.name, item.grade, item.subject].filter(Boolean).join(' · ')
        ),
        classIndex
      })
      this.applyFilter()
      if (this.data.mode === 'student' && selectedStudent && studentIndex >= 0) {
        this.loadStudent(Number(selectedStudent.id), false)
      }
      if (this.data.mode === 'class') {
        const classToLoad =
          selectedClass && classIndex >= 0 ? classes[classIndex] : classes[0]
        if (classToLoad) {
          this.setData({
            selectedClass: classToLoad,
            classIndex: classes.findIndex(
              (item) => Number(item.id) === Number(classToLoad.id)
            )
          })
          this.loadClass(Number(classToLoad.id), false)
        }
      }
    } catch (error) {
      this.setData({ loading: false })
      wx.showToast({ title: error.message || '加载失败', icon: 'none' })
    }
  },

  openDetail(event) {
    wx.navigateTo({
      url: '/pages/grade-detail/grade-detail?id=' + event.currentTarget.dataset.id
    })
  },

  changeSubject(event) {
    this.setData({ subjectFilter: event.currentTarget.dataset.value })
    this.applyFilter()
  },

  buildSubjectGroups(items, previousGroups) {
    const previousByKey = new Map(
      (previousGroups || []).map((group) => [group.key, group])
    )
    const subjectMap = new Map()
    items.forEach((item) => {
      const subject = normalizedSubject(item.subject)
      if (!subjectMap.has(subject)) {
        subjectMap.set(subject, {
          key: subject,
          subject,
          items: []
        })
      }
      subjectMap.get(subject).items.push(item)
    })
    return Array.from(subjectMap.values())
      .map((group) => {
        const previous = previousByKey.get(group.key)
        return {
          ...group,
          count: group.items.length,
          expanded: Boolean(previous && previous.expanded)
        }
      })
      .sort((a, b) => {
        const rankOrder = subjectRank(a.subject) - subjectRank(b.subject)
        return rankOrder || a.subject.localeCompare(b.subject, 'zh-CN')
      })
  },

  buildGradeGroups(items, previousGroups) {
    const previousByKey = new Map(
      (previousGroups || []).map((group) => [group.key, group])
    )
    const gradeMap = new Map()
    items.forEach((item) => {
      const grade = normalizedGrade(item.grade)
      if (!gradeMap.has(grade)) {
        gradeMap.set(grade, {
          key: grade,
          grade,
          items: []
        })
      }
      gradeMap.get(grade).items.push(item)
    })
    return Array.from(gradeMap.values())
      .map((group) => {
        const previous = previousByKey.get(group.key)
        return {
          ...group,
          count: group.items.length,
          expanded: Boolean(previous && previous.expanded),
          subjectGroups: this.buildSubjectGroups(
            group.items,
            previous ? previous.subjectGroups : []
          )
        }
      })
      .sort((a, b) => {
        const rankOrder = gradeRank(a.grade) - gradeRank(b.grade)
        return rankOrder || a.grade.localeCompare(b.grade, 'zh-CN')
      })
  },

  buildSchoolGroups(items) {
    const previousGroups = this.data.schoolGroups || []
    const previousByKey = new Map(
      previousGroups.map((group) => [group.key, group])
    )
    const groupMap = new Map()
    items.forEach((rawItem) => {
      const item = decorateExamForDisplay(rawItem)
      const key = schoolKey(item.school)
      if (!groupMap.has(key)) {
        groupMap.set(key, {
          key,
          school: key,
          items: []
        })
      }
      groupMap.get(key).items.push(item)
    })
    const groups = Array.from(groupMap.values())
      .map((group) => {
        const previous = previousByKey.get(group.key)
        const first = group.items[0] || {}
        const gradeGroups = this.buildGradeGroups(
          group.items,
          previous ? previous.gradeGroups : []
        )
        const subjectCountMap = new Map()
        group.items.forEach((it) => {
          const subj = normalizedSubject(it.subject)
          subjectCountMap.set(subj, (subjectCountMap.get(subj) || 0) + 1)
        })
        const subjectTabs = Array.from(subjectCountMap.entries())
          .map(([subject, count]) => ({ subject, count }))
          .sort((a, b) => {
            const rankOrder = subjectRank(a.subject) - subjectRank(b.subject)
            return rankOrder || a.subject.localeCompare(b.subject, 'zh-CN')
          })
        const singleSubject = subjectTabs.length <= 1
        const latestSubject = first ? normalizedSubject(first.subject) : ''
        const gradeNames = gradeGroups.map((g) => g.grade)
        const namedGrades = gradeNames.filter((g) => g && g !== '未设置年级')
        const singleGrade = gradeGroups.length <= 1
        const singleGradeLabel =
          gradeGroups.length === 1 ? gradeGroups[0].grade : '全部年级'
        const scoredExams = group.items.filter(
          (it) => it.hasAverage && Number(it.full_score || 0) > 0
        )
        const avgRate = scoredExams.length
          ? Math.round(
              scoredExams.reduce(
                (sum, it) =>
                  sum + (Number(it.average) / Number(it.full_score)) * 100,
                0
              ) / scoredExams.length
            ) + '%'
          : '—'
        return {
          ...group,
          count: group.items.length,
          gradeGroups,
          gradeTabs: ['全部', ...gradeNames],
          subjectTabs,
          singleSubject,
          latestSubject,
          singleGrade,
          singleGradeLabel,
          gradesSummaryText: namedGrades.length
            ? '涵盖' + namedGrades.join('、')
            : '未细分年级',
          averageRateText: avgRate,
          latest_date: first.exam_date || '',
          latest_text:
            (first.month || '') +
            (first.day && first.day !== '—' ? Number(first.day) : '') +
            (first.day && first.day !== '—' ? '日' : ''),
          expanded: Boolean(previous && previous.expanded)
        }
      })
      .sort((a, b) => {
        const dateOrder = String(b.latest_date).localeCompare(
          String(a.latest_date)
        )
        return dateOrder || a.school.localeCompare(b.school, 'zh-CN')
      })
    if (!previousGroups.length && groups.length) {
      const school = groups[0]
      school.expanded = true
      const grade = latestGroup(school.gradeGroups)
      if (grade) {
        grade.expanded = true
        const subject = latestGroup(grade.subjectGroups)
        if (subject) subject.expanded = true
      }
    }
    return groups
  },

  resolveActiveSchoolStage(
    schoolGroups,
    preferredSchoolKey,
    preferredSubject,
    preferredGrade,
    preferredCategory
  ) {
    if (!schoolGroups || !schoolGroups.length) {
      return {
        schoolGroups: [],
        activeSchoolKey: '',
        activeSubjectKey: '',
        activeGradeFilter: '全部',
        activeCategoryFilter: '全部',
        activeCategoryTabs: [],
        activeStageMeta: null,
        activeSchoolGroup: null,
        activeSchoolExams: []
      }
    }
    const targetSchool =
      schoolGroups.find((g) => g.key === preferredSchoolKey) || schoolGroups[0]
    const subjectTabs = targetSchool.subjectTabs || []
    const validSubjects = subjectTabs.map((item) => item.subject)
    const nextSubject = validSubjects.includes(preferredSubject)
      ? preferredSubject
      : validSubjects.includes(targetSchool.latestSubject)
        ? targetSchool.latestSubject
        : validSubjects[0] || ''
    const subjectExams = nextSubject
      ? targetSchool.items.filter(
          (item) => normalizedSubject(item.subject) === nextSubject
        )
      : targetSchool.items

    const gradeSet = new Set()
    subjectExams.forEach((item) => gradeSet.add(normalizedGrade(item.grade)))
    const subjectGrades = Array.from(gradeSet).sort((a, b) => {
      const rankOrder = gradeRank(a) - gradeRank(b)
      return rankOrder || a.localeCompare(b, 'zh-CN')
    })
    const singleGrade = subjectGrades.length <= 1
    const singleGradeLabel =
      subjectGrades.length === 1 ? subjectGrades[0] : '全部年级'
    const gradeTabs = ['全部', ...subjectGrades]
    const nextGrade =
      !singleGrade && gradeTabs.includes(preferredGrade)
        ? preferredGrade
        : '全部'
    const gradeFilteredExams =
      nextGrade === '全部'
        ? subjectExams
        : subjectExams.filter(
            (item) => normalizedGrade(item.grade) === nextGrade
          )

    const catCountMap = new Map()
    gradeFilteredExams.forEach((item) => {
      const cat = item.categoryLabel || normalizedCategory(item.category)
      catCountMap.set(cat, (catCountMap.get(cat) || 0) + 1)
    })
    const sortedCats = Array.from(catCountMap.entries())
      .map(([label, count]) => ({ label, count }))
      .sort((a, b) => {
        const rankOrder = categoryRank(a.label) - categoryRank(b.label)
        return rankOrder || a.label.localeCompare(b.label, 'zh-CN')
      })
    const showCategoryBar = sortedCats.length > 1
    const activeCategoryTabs = showCategoryBar
      ? [
          {
            key: '全部',
            label: '全部',
            count: gradeFilteredExams.length,
            tone: 'all'
          },
          ...sortedCats.map((cat) => ({
            key: cat.label,
            label: cat.label,
            count: cat.count,
            tone: isMajorExam({ category: cat.label }) ? 'major' : 'quiz'
          }))
        ]
      : []
    const validCatKeys = activeCategoryTabs.map((item) => item.key)
    const nextCategory =
      showCategoryBar && validCatKeys.includes(preferredCategory)
        ? preferredCategory
        : '全部'
    const activeSchoolExams =
      nextCategory === '全部'
        ? gradeFilteredExams
        : gradeFilteredExams.filter(
            (item) => item.categoryLabel === nextCategory
          )

    const scoredExams = gradeFilteredExams.filter(
      (item) => item.hasAverage && Number(item.full_score || 0) > 0
    )
    const averageRateText = scoredExams.length
      ? Math.round(
          scoredExams.reduce(
            (sum, item) =>
              sum + (Number(item.average) / Number(item.full_score)) * 100,
            0
          ) / scoredExams.length
        ) + '%'
      : '—'
    const namedGrades = subjectGrades.filter((g) => g && g !== '未设置年级')
    const singleSubject = Boolean(targetSchool.singleSubject)
    let subSummaryText = (singleSubject ? '仅授 ' : '已锁定：') + nextSubject
    if (namedGrades.length > 1) {
      subSummaryText += ' · 涵盖' + namedGrades.join('、')
    } else if (namedGrades.length === 1) {
      subSummaryText += ' · ' + namedGrades[0]
    }
    const activeStageMeta = {
      subjectLabel: nextSubject,
      singleSubject,
      subjectTabs,
      gradeTabs,
      singleGrade,
      singleGradeLabel,
      showGradeBadge: !singleGrade && nextGrade === '全部',
      examCount: gradeFilteredExams.length,
      averageRateText,
      subSummaryText,
      showCategoryBar
    }

    return {
      schoolGroups,
      activeSchoolKey: targetSchool.key,
      activeSubjectKey: nextSubject,
      activeGradeFilter: nextGrade,
      activeCategoryFilter: nextCategory,
      activeCategoryTabs,
      activeStageMeta,
      activeSchoolGroup: targetSchool,
      activeSchoolExams
    }
  },

  selectSchool(event) {
    const key = event.currentTarget.dataset.key
    if (!key) return
    const schoolGroups = this.data.schoolGroups.map((group) => ({
      ...group,
      expanded: group.key === key
    }))
    this.syncActiveSchoolStage(
      schoolGroups,
      key,
      this.data.activeSubjectKey,
      '全部',
      '全部',
      false
    )
  },

  toggleSchoolDrawer() {
    this.setData({ showSchoolDrawer: !this.data.showSchoolDrawer })
  },

  selectSchoolSubject(event) {
    const subject = event.currentTarget.dataset.subject || ''
    if (!subject || subject === this.data.activeSubjectKey) return
    this.syncActiveSchoolStage(
      this.data.schoolGroups,
      this.data.activeSchoolKey,
      subject,
      '全部',
      '全部',
      false
    )
  },

  selectSchoolGrade(event) {
    const grade = event.currentTarget.dataset.grade || '全部'
    this.syncActiveSchoolStage(
      this.data.schoolGroups,
      this.data.activeSchoolKey,
      this.data.activeSubjectKey,
      grade,
      '全部',
      this.data.showSchoolDrawer
    )
  },

  selectExamCategory(event) {
    const category = event.currentTarget.dataset.category || '全部'
    this.syncActiveSchoolStage(
      this.data.schoolGroups,
      this.data.activeSchoolKey,
      this.data.activeSubjectKey,
      this.data.activeGradeFilter,
      category,
      this.data.showSchoolDrawer
    )
  },

  syncActiveSchoolStage(
    schoolGroups,
    preferredSchoolKey,
    preferredSubject,
    preferredGrade,
    preferredCategory,
    showDrawer
  ) {
    const stage = this.resolveActiveSchoolStage(
      schoolGroups,
      preferredSchoolKey,
      preferredSubject,
      preferredGrade,
      preferredCategory
    )
    this.setData({
      ...stage,
      showSchoolDrawer: schoolGroups && schoolGroups.length ? Boolean(showDrawer) : false
    })
  },

  toggleSchool(event) {
    const key = event.currentTarget.dataset.key
    const schoolGroups = this.data.schoolGroups.map((group) =>
      group.key === key
        ? { ...group, expanded: !group.expanded }
        : group
    )
    this.setData({
      schoolGroups,
      allSchoolsExpanded: schoolGroupsExpanded(schoolGroups)
    })
    this.syncActiveSchoolStage(
      schoolGroups,
      key,
      this.data.activeSubjectKey,
      '全部',
      '全部',
      false
    )
  },

  toggleGrade(event) {
    const schoolKeyValue = event.currentTarget.dataset.schoolKey
    const gradeKey = event.currentTarget.dataset.gradeKey
    const schoolGroups = this.data.schoolGroups.map((school) => {
      if (school.key !== schoolKeyValue) return school
      return {
        ...school,
        gradeGroups: school.gradeGroups.map((grade) =>
          grade.key === gradeKey
            ? { ...grade, expanded: !grade.expanded }
            : grade
        )
      }
    })
    this.setData({
      schoolGroups,
      allSchoolsExpanded: schoolGroupsExpanded(schoolGroups)
    })
  },

  toggleSubject(event) {
    const schoolKeyValue = event.currentTarget.dataset.schoolKey
    const gradeKey = event.currentTarget.dataset.gradeKey
    const subjectKey = event.currentTarget.dataset.subjectKey
    const schoolGroups = this.data.schoolGroups.map((school) => {
      if (school.key !== schoolKeyValue) return school
      return {
        ...school,
        gradeGroups: school.gradeGroups.map((grade) => {
          if (grade.key !== gradeKey) return grade
          return {
            ...grade,
            subjectGroups: grade.subjectGroups.map((subject) =>
              subject.key === subjectKey
                ? { ...subject, expanded: !subject.expanded }
                : subject
            )
          }
        })
      }
    })
    this.setData({
      schoolGroups,
      allSchoolsExpanded: schoolGroupsExpanded(schoolGroups)
    })
  },

  toggleAllSchools() {
    const expand = !this.data.allSchoolsExpanded
    const schoolGroups = this.data.schoolGroups.map((school) => ({
      ...school,
      expanded: expand,
      gradeGroups: school.gradeGroups.map((grade) => ({
        ...grade,
        expanded: expand,
        subjectGroups: grade.subjectGroups.map((subject) => ({
          ...subject,
          expanded: expand
        }))
      }))
    }))
    this.setData({
      schoolGroups,
      allSchoolsExpanded: expand && schoolGroupsExpanded(schoolGroups)
    })
  },

  changeMode(event) {
    const mode = event.currentTarget.dataset.mode
    if (!mode || mode === this.data.mode) return
    this.setData({ mode }, () => {
      if (mode !== 'class') return
      const selectedClass = this.data.selectedClass
      const classToLoad = selectedClass || this.data.classes[0]
      if (!classToLoad) return
      const classIndex = this.data.classes.findIndex(
        (item) => Number(item.id) === Number(classToLoad.id)
      )
      this.setData({ selectedClass: classToLoad, classIndex })
      this.loadClass(Number(classToLoad.id), !selectedClass)
    })
  },

  changeStudent(event) {
    const studentIndex = Number(event.detail.value)
    const student = this.data.students[studentIndex]
    if (!student) return
    this.setData({ studentIndex })
    this.loadStudent(Number(student.id))
  },

  async loadStudent(studentId, showLoading = true) {
    if (showLoading) this.setData({ studentLoading: true })
    try {
      const data = await api.get('/api/student-report/' + studentId)
      const student = data.student || {}
      const grades = (data.items || []).map((item) => {
        const score = Number(item.score)
        const fullScore = Number(item.full_score || 0)
        const hasScore =
          item.score !== null &&
          item.score !== undefined &&
          Number.isFinite(score) &&
          fullScore > 0
        return {
          ...item,
          has_score: hasScore,
          score_text: hasScore
            ? score + '/' + fullScore
            : item.status || '未录入',
          rate_text: hasScore ? Math.round((score / fullScore) * 100) + '%' : '—'
        }
      })
      const scored = grades.filter((item) => item.has_score)
      const averageRate = scored.length
        ? scored.reduce(
            (sum, item) =>
              sum + (Number(item.score) / Number(item.full_score)) * 100,
            0
          ) / scored.length
        : null
      this.setData({
        selectedStudent: {
          ...student,
          initial: String(student.name || '?').slice(0, 1),
          classesText:
            student.classes && student.classes.length
              ? student.classes.join('、')
              : '当前没有班级'
        },
        studentGrades: grades,
        studentStats: {
          recordedCount: scored.length,
          latestText: scored.length ? scored[0].score_text : '—',
          averageRateText:
            averageRate === null ? '—' : Math.round(averageRate) + '%'
        },
        studentLoading: false
      })
    } catch (error) {
      this.setData({ studentLoading: false })
      wx.showToast({ title: error.message || '学生成绩加载失败', icon: 'none' })
    }
  },

  changeClass(event) {
    const classIndex = Number(event.detail.value)
    const selectedClass = this.data.classes[classIndex]
    if (!selectedClass) return
    this.setData({ classIndex, selectedClass })
    this.loadClass(Number(selectedClass.id))
  },

  async loadClass(classId, showLoading = true) {
    if (showLoading) this.setData({ classLoading: true })
    try {
      const data = await api.get('/api/class-report/' + classId)
      const classInfo = data.class || {}
      const grades = (data.items || []).map((item) => {
        const averageScore = item.average_score
        const fullScore = Number(item.full_score || 0)
        const hasScore =
          averageScore !== null &&
          averageScore !== undefined &&
          Number.isFinite(Number(averageScore)) &&
          fullScore > 0
        const averageRate = Number(item.average_rate)
        return {
          ...item,
          score: hasScore ? Number(averageScore) : null,
          has_score: hasScore,
          score_text: hasScore
            ? Number(averageScore).toFixed(1).replace(/\.0$/, '') +
              '/' +
              fullScore
            : item.status || '未录入',
          rate_text:
            hasScore && Number.isFinite(averageRate)
              ? Math.round(averageRate) + '%'
              : '—',
          recorded_text:
            String(item.recorded_count || 0) +
            '/' +
            String(item.expected_count || 0) +
            ' 已录'
        }
      })
      const scored = grades.filter((item) => item.has_score)
      const averageRate = scored.length
        ? scored.reduce(
            (sum, item) => sum + Number(item.average_rate || 0),
            0
          ) / scored.length
        : null
      this.setData({
        selectedClass: {
          ...classInfo,
          initial: String(classInfo.name || '班').slice(0, 1),
          metaText:
            [classInfo.grade, classInfo.subject].filter(Boolean).join(' · ') ||
            '未设置年级和科目'
        },
        classGrades: grades,
        classStats: {
          memberCount: Number(classInfo.member_count || 0),
          recordedCount: scored.length,
          latestText: scored.length ? scored[0].score_text : '—',
          averageRateText:
            averageRate === null ? '—' : Math.round(averageRate) + '%'
        },
        classLoading: false
      })
    } catch (error) {
      this.setData({ classLoading: false })
      wx.showToast({ title: error.message || '班级成绩加载失败', icon: 'none' })
    }
  },

  selectAcademicYear(event) {
    const year = String(event.currentTarget.dataset.year || '')
    if (!year || year === this.data.activeAcademicYear) return
    this.setData({ activeAcademicYear: year }, () => {
      this.applyFilter()
    })
  },

  applyFilter() {
    const filter = this.data.subjectFilter
    const visibleItems =
      filter === '全部'
        ? this.data.items
        : this.data.items.filter((item) => item.subject === filter)
    const nowAcademicYear = currentAcademicYear()
    let academicYearTabs = []
    let activeAcademicYear = ''
    let showAcademicYearBar = false
    let activeAcademicYearArchived = false
    let yearItems = visibleItems
    if (this.data.isTeacher && visibleItems.length) {
      const yearCountMap = new Map()
      visibleItems.forEach((item) => {
        const key = academicYearKeyFromExam(item)
        if (!yearCountMap.has(key)) {
          const yearNum = key === 'unknown' ? null : Number(key)
          yearCountMap.set(key, {
            key,
            year: yearNum,
            label:
              item.academic_year_label && key !== 'unknown'
                ? item.academic_year_label
                : academicYearLabel(yearNum),
            count: 0,
            isCurrent: yearNum !== null && yearNum === nowAcademicYear,
            archived: yearNum !== null && yearNum < nowAcademicYear
          })
        }
        yearCountMap.get(key).count += 1
      })
      academicYearTabs = Array.from(yearCountMap.values()).sort((a, b) => {
        if (a.key === 'unknown' && b.key !== 'unknown') return 1
        if (b.key === 'unknown' && a.key !== 'unknown') return -1
        return Number(b.year || 0) - Number(a.year || 0)
      })
      showAcademicYearBar = academicYearTabs.length > 1
      const validKeys = academicYearTabs.map((tab) => tab.key)
      if (validKeys.includes(this.data.activeAcademicYear)) {
        activeAcademicYear = this.data.activeAcademicYear
      } else {
        const currentTab = academicYearTabs.find((tab) => tab.isCurrent)
        activeAcademicYear = currentTab
          ? currentTab.key
          : academicYearTabs[0].key
      }
      const activeTab = academicYearTabs.find(
        (tab) => tab.key === activeAcademicYear
      )
      activeAcademicYearArchived = Boolean(activeTab && activeTab.archived)
      if (showAcademicYearBar) {
        yearItems = visibleItems.filter(
          (item) => academicYearKeyFromExam(item) === activeAcademicYear
        )
      }
    }
    const schoolGroups = this.data.isTeacher
      ? this.buildSchoolGroups(yearItems)
      : []
    const scored = visibleItems.filter((item) => {
      const score = Number(item.score)
      const fullScore = Number(item.full_score || 0)
      return (
        item.score !== null &&
        item.score !== undefined &&
        Number.isFinite(score) &&
        fullScore > 0
      )
    })
    const averageRate = scored.length
      ? scored.reduce(
          (sum, item) =>
            sum + (Number(item.score) / Number(item.full_score)) * 100,
          0
        ) / scored.length
      : null
    const bestRate = scored.length
      ? Math.max(
          ...scored.map(
            (item) => (Number(item.score) / Number(item.full_score)) * 100
          )
        )
      : null
    const latestIndex = visibleItems.findIndex((item) => item.has_score)
    let latestGrade = null
    if (latestIndex >= 0) {
      const latest = visibleItems[latestIndex]
      const previous = visibleItems
        .slice(latestIndex + 1)
        .find((item) => item.has_score)
      const delta =
        previous && Number.isFinite(Number(latest.rate_value))
          ? Number(latest.rate_value) - Number(previous.rate_value)
          : null
      const wrongCount = wrongQuestionCount(latest.wrong_qs)
      latestGrade = {
        ...latest,
        weakText: latest.knowledge || latest.reasons || '暂无薄弱点记录',
        wrongText: wrongCount ? '错题 ' + wrongCount + ' 道' : '暂无错题记录',
        deltaText:
          delta === null
            ? ''
            : '较上次 ' + (delta >= 0 ? '+' : '') + formatNumber(delta, 1) + '%',
        deltaTone:
          delta === null ? 'flat' : delta > 0 ? 'up' : delta < 0 ? 'down' : 'flat'
      }
    }
    const stage = this.resolveActiveSchoolStage(
      schoolGroups,
      this.data.activeSchoolKey,
      this.data.activeSubjectKey,
      this.data.activeGradeFilter,
      this.data.activeCategoryFilter
    )

    this.setData({
      visibleItems,
      academicYearTabs,
      activeAcademicYear,
      showAcademicYearBar,
      activeAcademicYearArchived,
      ...stage,
      allSchoolsExpanded: schoolGroupsExpanded(schoolGroups),
      latestGrade,
      studentChartStats: {
        recordedCount: scored.length,
        latestText: scored.length ? scored[0].score_text : '—',
        averageRateText:
          averageRate === null ? '—' : Math.round(averageRate) + '%',
        bestRateText:
          bestRate === null ? '—' : Math.round(bestRate) + '%'
      }
    }, () => {
      this.animateLatest(latestGrade)
    })
  },

  animateLatest(latestGrade) {
    if (!latestGrade || !latestGrade.has_score) {
      this.setData({ latestScoreDisplay: 0, latestRateDisplay: 0 })
      return
    }
    const scorePrecision = Number.isInteger(Number(latestGrade.score_value)) ? 0 : 1
    wx.nextTick(() => {
      countUp.run(
        this,
        'latestScoreDisplay',
        Number(latestGrade.score_value),
        600,
        scorePrecision
      )
      countUp.run(
        this,
        'latestRateDisplay',
        Number(latestGrade.rate_value),
        600,
        1
      )
    })
  },

  openExams() {
    wx.navigateTo({ url: '/pages/exams/exams' })
  },

  openTeacherProfile() {
    const user = (getApp().globalData && getApp().globalData.user) || {}
    if (this.data.isDemo) {
      wx.navigateTo({
        url: '/pages/teacher-profile/teacher-profile?demo=1'
      })
      return
    }
    wx.navigateTo({
      url:
        '/pages/teacher-profile/teacher-profile?teacher=' +
        encodeURIComponent(user.teacher_username || 'teacher')
    })
  }
})
