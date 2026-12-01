function pad(value) {
  return String(value).padStart(2, '0')
}

function localDate(value) {
  const date = value ? new Date(value) : new Date()
  return date.getFullYear() + '-' + pad(date.getMonth() + 1) + '-' + pad(date.getDate())
}

function displayDate(value) {
  if (!value) return ''
  const parts = String(value).split('-')
  if (parts.length !== 3) return value
  return Number(parts[1]) + '月' + Number(parts[2]) + '日'
}

function statusClass(status) {
  if (status === '已上课') return 'status-done'
  if (status === '待上课') return 'status-pending'
  return 'status-muted'
}

function initials(name) {
  const text = String(name || '智').trim()
  if (!text) return '智'
  if (/^(review_teacher|demo_teacher|teacher)/i.test(text)) return '师'
  if (/^(review_student|demo_student|student)/i.test(text)) return '生'
  if (/^[a-zA-Z0-9_.-]+$/.test(text)) {
    return text.slice(0, 1).toUpperCase()
  }
  if (text.startsWith('演示')) {
    const rest = text.replace(/^演示(学生|老师|家长)?/, '').trim()
    if (rest) return rest.slice(0, 1)
    if (text.indexOf('老师') >= 0) return '师'
    if (text.indexOf('家长') >= 0) return '家'
    return '演'
  }
  if (text.endsWith('老师') && text.length > 2) {
    return text.slice(0, 1)
  }
  return text.slice(0, 1)
}

const COMPULSORY_GRADE_LADDER = [
  '一年级',
  '二年级',
  '三年级',
  '四年级',
  '五年级',
  '六年级',
  '初一',
  '初二',
  '初三'
]

const HIGH_SCHOOL_GRADE_LADDER = ['高一', '高二', '高三']

const GRADE_LADDERS = [COMPULSORY_GRADE_LADDER, HIGH_SCHOOL_GRADE_LADDER]

const GRADE_LADDER = [
  ...COMPULSORY_GRADE_LADDER,
  ...HIGH_SCHOOL_GRADE_LADDER
]

const GRADE_ALIASES = {
  小一: '一年级',
  小二: '二年级',
  小三: '三年级',
  小四: '四年级',
  小五: '五年级',
  小六: '六年级',
  小学一年级: '一年级',
  小学二年级: '二年级',
  小学三年级: '三年级',
  小学四年级: '四年级',
  小学五年级: '五年级',
  小学六年级: '六年级',
  七年级: '初一',
  初中一年级: '初一',
  八年级: '初二',
  初中二年级: '初二',
  九年级: '初三',
  初中三年级: '初三',
  高中一年级: '高一',
  高中二年级: '高二',
  高中三年级: '高三',
  十年级: '高一',
  十一年级: '高二',
  十二年级: '高三'
}

function currentAcademicYear(dateInput) {
  const d = dateInput ? new Date(dateInput) : new Date()
  const year = d.getFullYear()
  const month = d.getMonth() + 1
  // 每年 9 月 1 日起进入新学年
  return month >= 9 ? year : year - 1
}

function normalizeGradeName(rawGrade) {
  const clean = String(rawGrade || '').trim().replace(/\s+/g, '')
  if (!clean) return ''
  return GRADE_ALIASES[clean] || clean
}

function promoteGrade(rawGrade, yearsElapsed) {
  const normalized = normalizeGradeName(rawGrade)
  if (!normalized) return ''
  const delta = Math.max(0, Number(yearsElapsed) || 0)
  // 每年 9 月升一级：小学/初中到初三封顶，高中高一→高二→高三封顶
  for (let i = 0; i < GRADE_LADDERS.length; i += 1) {
    const ladder = GRADE_LADDERS[i]
    const idx = ladder.indexOf(normalized)
    if (idx >= 0) {
      const nextIdx = Math.min(ladder.length - 1, idx + delta)
      return ladder[nextIdx]
    }
  }
  return String(rawGrade || '').trim()
}

module.exports = {
  COMPULSORY_GRADE_LADDER,
  HIGH_SCHOOL_GRADE_LADDER,
  GRADE_LADDERS,
  GRADE_LADDER,
  localDate,
  displayDate,
  statusClass,
  initials,
  currentAcademicYear,
  normalizeGradeName,
  promoteGrade
}
