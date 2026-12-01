const STORAGE_PREFIX = 'zhiflow.teacherPublicProfile.'

const LIMITS = {
  name: 20,
  subject: 20,
  intro: 56,
  wechat: 40
}

const DEMO_PROFILE = {
  teacherUsername: 'demo_teacher',
  name: '演示老师',
  subject: '数学',
  intro:
    '专注初中数学教学，关注每个孩子的学习习惯和阶段进步，欢迎交流课程与学习安排。',
  wechatEnabled: true,
  wechat: 'zhiflow_demo',
  demo: true
}

function cleanText(value, limit) {
  return String(value || '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, limit)
}

function normalize(profile) {
  const source = profile || {}
  const wechat = cleanText(source.wechat, LIMITS.wechat)
  return {
    teacherUsername: cleanText(source.teacherUsername || source.teacher, 80),
    name: cleanText(source.name, LIMITS.name) || '任课老师',
    subject: cleanText(source.subject, LIMITS.subject),
    intro: cleanText(source.intro, LIMITS.intro),
    wechatEnabled: Boolean(source.wechatEnabled && wechat),
    wechat,
    demo: Boolean(source.demo)
  }
}

function storage() {
  return typeof wx === 'undefined' ? null : wx
}

function storageKey(username) {
  const value = cleanText(username, 80)
  return value ? STORAGE_PREFIX + value : ''
}

function nameFromAccount(username) {
  const value = cleanText(username, 80)
  if (!value) return '任课老师'
  if (/老师$/.test(value)) return value
  return value + ' 老师'
}

function loadForTeacher(username, fallbackName, fallbackSubject) {
  const key = storageKey(username)
  const store = storage()
  if (key && store) {
    try {
      const saved = store.getStorageSync(key)
      if (saved) {
        return normalize({
          ...saved,
          teacherUsername: username,
          name: saved.name || fallbackName
        })
      }
    } catch (error) {
      // 本地名片损坏时使用账号资料重新生成。
    }
  }
  return normalize({
    teacherUsername: username,
    name: fallbackName || nameFromAccount(username),
    subject: fallbackSubject || '',
    intro: '',
    wechatEnabled: false,
    wechat: ''
  })
}

function saveForTeacher(username, profile) {
  const normalized = normalize({
    ...profile,
    teacherUsername: username,
    demo: false
  })
  const key = storageKey(username)
  const store = storage()
  if (!key || !store) return normalized
  store.setStorageSync(key, {
    name: normalized.name,
    subject: normalized.subject,
    intro: normalized.intro,
    wechatEnabled: normalized.wechatEnabled,
    wechat: normalized.wechat
  })
  return normalized
}

function safeDecode(value) {
  const text = String(value || '')
  if (!text) return ''
  try {
    return decodeURIComponent(text)
  } catch (error) {
    return text
  }
}

function fromQuery(query) {
  const source = query || {}
  return normalize({
    teacherUsername: safeDecode(source.teacher),
    name: safeDecode(source.name),
    subject: safeDecode(source.subject),
    intro: safeDecode(source.intro),
    wechatEnabled: safeDecode(source.wechatEnabled) === '1',
    wechat: safeDecode(source.wechat),
    demo: safeDecode(source.demo) === '1'
  })
}

function buildSharePath(profile) {
  const normalized = normalize(profile)
  const params = [
    'teacher=' + encodeURIComponent(normalized.teacherUsername),
    'name=' + encodeURIComponent(normalized.name)
  ]
  if (normalized.subject) {
    params.push('subject=' + encodeURIComponent(normalized.subject))
  }
  if (normalized.intro) {
    params.push('intro=' + encodeURIComponent(normalized.intro))
  }
  if (normalized.wechatEnabled && normalized.wechat) {
    params.push('wechatEnabled=1')
    params.push('wechat=' + encodeURIComponent(normalized.wechat))
  }
  if (normalized.demo) params.push('demo=1')
  return '/pages/teacher-profile/teacher-profile?' + params.join('&')
}

function shareTitle(profile) {
  const normalized = normalize(profile)
  const subject = normalized.subject
    ? normalized.subject + '老师'
    : '老师'
  return normalized.name + ' · ' + subject
}

module.exports = {
  DEMO_PROFILE,
  LIMITS,
  buildSharePath,
  fromQuery,
  loadForTeacher,
  nameFromAccount,
  normalize,
  saveForTeacher,
  shareTitle
}
