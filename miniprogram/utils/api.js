function appInstance() {
  return getApp()
}

function apiBaseUrl() {
  const app = appInstance()
  return ((app && app.globalData && app.globalData.apiBaseUrl) || '').replace(
    /\/+$/,
    ''
  )
}

function token() {
  const app = appInstance()
  return (
    (app && app.globalData && app.globalData.token) ||
    wx.getStorageSync('token') ||
    ''
  )
}

function currentUser() {
  const app = appInstance()
  return (app && app.globalData && app.globalData.user) || wx.getStorageSync('user') || null
}

function isGuardianSession(user) {
  const u = user || currentUser()
  return Boolean(
    u &&
      u.role === 'student' &&
      (u.login_method === 'wechat_guardian' || u.demo_mode)
  )
}

function hiddenTeacherMap() {
  try {
    const raw = wx.getStorageSync('guardian_hidden_teachers')
    return raw && typeof raw === 'object' ? raw : {}
  } catch (e) {
    return {}
  }
}

function saveHiddenTeacherMap(map) {
  try {
    wx.setStorageSync('guardian_hidden_teachers', map || {})
  } catch (e) {
    // ignore storage errors
  }
}

function storedPeerSessions() {
  try {
    const list = wx.getStorageSync('guardian_peer_sessions')
    return Array.isArray(list) ? list : []
  } catch (e) {
    return []
  }
}

function savePeerSessions(list) {
  try {
    wx.setStorageSync('guardian_peer_sessions', Array.isArray(list) ? list : [])
  } catch (e) {
    // ignore storage errors
  }
}

function formatTeacherLabel(rawName, fallbackSubject) {
  const text = String(rawName || '').trim()
  if (!text || text === 'review_teacher' || text === 'demo_teacher' || text === 'teacher') {
    return fallbackSubject === '英语' ? '张老师' : '林老师'
  }
  if (/^teacher[_-]?a$/i.test(text)) return '林老师'
  if (/^teacher[_-]?b$/i.test(text)) return '张老师'
  return text
}

function isSameChildProfile(peer, user) {
  if (!peer || !user) return false
  const peerProfileId = Number(
    peer.profileId || (peer.user && peer.user.profile_id) || 0
  )
  const userProfileId = Number(user.profile_id || 0)
  return (
    peerProfileId > 0 &&
    userProfileId > 0 &&
    peerProfileId === userProfileId
  )
}

function getGuardianTeachers(userOverride) {
  const user = userOverride || currentUser()
  if (!isGuardianSession(user)) return []
  const hiddenMap = hiddenTeacherMap()
  if (user.demo_mode) {
    return [
      {
        key: 'demo_math',
        name: '林老师',
        subject: '数学',
        label: '林老师 · 数学',
        initial: '数',
        hidden: Boolean(hiddenMap.demo_math),
        isPrimary: true
      },
      {
        key: 'demo_english',
        name: '张老师',
        subject: '英语',
        label: '张老师 · 英语',
        initial: '英',
        hidden: Boolean(hiddenMap.demo_english),
        isPrimary: false
      }
    ]
  }

  const primaryKey =
    'primary:' + String(user.teacher_username || user.db_slug || 'default')
  const primaryName = formatTeacherLabel(user.teacher_username, '')
  const teachers = [
    {
      key: primaryKey,
      name: primaryName,
      subject: user.subject || '主修科目',
      label: primaryName,
      initial: primaryName.slice(0, 1),
      hidden: Boolean(hiddenMap[primaryKey]),
      isPrimary: true,
      token: token()
    }
  ]

  const peers = storedPeerSessions().filter(
    (peer) => peer && peer.token && isSameChildProfile(peer, user)
  )
  peers.forEach((peer) => {
    const key = 'peer:' + String(peer.choiceId || peer.teacherName || '')
    if (teachers.some((t) => t.key === key)) return
    const name = formatTeacherLabel(peer.teacherName, peer.subject)
    teachers.push({
      key,
      name,
      subject: peer.subject || '任课老师',
      label: name + (peer.subject ? ' · ' + peer.subject : ''),
      initial: (peer.subject || name || '师').slice(0, 1),
      hidden: Boolean(hiddenMap[key]),
      isPrimary: false,
      token: peer.token
    })
  })
  return teachers
}

function setGuardianTeacherHidden(teacherKey, hidden) {
  const map = { ...hiddenTeacherMap() }
  if (hidden) {
    map[teacherKey] = true
  } else {
    delete map[teacherKey]
  }
  saveHiddenTeacherMap(map)
  return getGuardianTeachers()
}

function requestWithAuth(method, path, data, customToken) {
  const authToken = customToken !== undefined ? customToken : token()
  return new Promise((resolve, reject) => {
    wx.request({
      url: apiBaseUrl() + path,
      method: method,
      data: data || {},
      timeout: 15000,
      header: {
        'Content-Type': 'application/json',
        Authorization: authToken ? 'Bearer ' + authToken : ''
      },
      success(res) {
        const body = res.data || {}
        if (res.statusCode >= 200 && res.statusCode < 300 && body.ok) {
          resolve(body.data)
          return
        }
        const message =
          (body.error && body.error.message) ||
          (res.statusCode === 0 ? '无法连接服务器' : '请求失败，请稍后重试')
        if (
          res.statusCode === 401 &&
          !path.startsWith('/api/auth/') &&
          customToken === undefined
        ) {
          appInstance().setSession('', null)
          wx.reLaunch({ url: '/pages/login/login' })
        }
        const error = new Error(message)
        error.statusCode = res.statusCode
        error.code = body.error && body.error.code
        reject(error)
      },
      fail() {
        reject(new Error('无法连接服务器，请检查网络和服务器地址'))
      }
    })
  })
}

function request(method, path, data) {
  return requestWithAuth(method, path, data)
}

function pad2(n) {
  return String(n).padStart(2, '0')
}

function todayDateStr() {
  const d = new Date()
  return [d.getFullYear(), pad2(d.getMonth() + 1), pad2(d.getDate())].join('-')
}

function buildDemoEnglishCourseForDate(dateStr, dateLabelStr) {
  return {
    id: -201,
    subject: '英语',
    teacher_key: 'demo_english',
    teacher_name: '张老师',
    target_type: '一对一',
    target_type_label: '一对一',
    target_name: '演示学生甲',
    plan_date: dateStr,
    date_label: dateLabelStr || '今天',
    start: '16:00',
    end: '17:30',
    location: '',
    status: '待上课',
    can_complete: false,
    feedback_status: 'published',
    demo_feedback_id: 9103
  }
}

function decorateGuardianHome(data, user) {
  if (!data || !isGuardianSession(user)) return data
  const teachers = getGuardianTeachers(user)
  const mathTeacher = teachers[0] || {
    key: 'demo_math',
    name: '林老师',
    hidden: false
  }
  const engTeacher = teachers[1] || {
    key: 'demo_english',
    name: '张老师',
    hidden: false
  }

  let courses = (data.courses || []).map((c) => ({
    ...c,
    teacher_key: c.teacher_key || mathTeacher.key,
    teacher_name: c.teacher_name || mathTeacher.name
  }))

  if (user.demo_mode) {
    const todayStr = todayDateStr()
    courses.push(
      buildDemoEnglishCourseForDate(todayStr, data.date_label || '今天')
    )
  }

  // 如果某位老师被家长设为“结课隐藏”，则过滤掉该老师所有未上/待上课程
  const hiddenKeys = new Set(
    teachers.filter((t) => t.hidden).map((t) => t.key)
  )
  courses = courses
    .filter((c) => !(hiddenKeys.has(c.teacher_key) && c.status !== '已上课'))
    .sort((a, b) => String(a.start || '').localeCompare(String(b.start || '')))

  let recentGrades = (data.recent_grades || []).map((g) => ({
    ...g,
    teacher_key: g.teacher_key || mathTeacher.key,
    teacher_name: g.teacher_name || mathTeacher.name
  }))

  if (user.demo_mode && !engTeacher.hidden) {
    recentGrades = [
      ...recentGrades,
      {
        exam_id: 1,
        name: '初三英语听说与阅读阶段测',
        subject: '英语',
        exam_date: todayDateStr(),
        score: 91,
        full_score: 100,
        status: '已录入',
        teacher_key: 'demo_english',
        teacher_name: '张老师'
      }
    ]
  }

  return {
    ...data,
    courses,
    recent_grades: recentGrades,
    summary: {
      ...(data.summary || {}),
      today_total: courses.length,
      today_pending: courses.filter((c) => c.status === '待上课').length
    }
  }
}

function decorateGuardianCourses(data, user) {
  if (!data || !isGuardianSession(user)) return data
  const teachers = getGuardianTeachers(user)
  const mathTeacher = teachers[0] || {
    key: 'demo_math',
    name: '林老师',
    hidden: false
  }
  const hiddenKeys = new Set(
    teachers.filter((t) => t.hidden).map((t) => t.key)
  )

  let courses = (data.courses || []).map((c) => ({
    ...c,
    teacher_key: c.teacher_key || mathTeacher.key,
    teacher_name: c.teacher_name || mathTeacher.name
  }))

  if (user.demo_mode) {
    const days = (data.range && data.range.days) || []
    const targetDay =
      days.find((d) => d.is_today) ||
      days[Math.min(2, Math.max(0, days.length - 1))]
    const dateStr = (targetDay && targetDay.date) || todayDateStr()
    const labelStr =
      targetDay && targetDay.weekday
        ? targetDay.weekday
        : todayDateStr()
    courses.push(buildDemoEnglishCourseForDate(dateStr, labelStr))
  }

  courses = courses
    .filter((c) => !(hiddenKeys.has(c.teacher_key) && c.status !== '已上课'))
    .sort((a, b) => {
      const d = String(a.plan_date || '').localeCompare(String(b.plan_date || ''))
      return d || String(a.start || '').localeCompare(String(b.start || ''))
    })

  const range = data.range ? { ...data.range } : { label: '', days: [] }
  if (Array.isArray(range.days)) {
    range.days = range.days.map((day) => ({
      ...day,
      count: courses.filter((c) => c.plan_date === day.date).length
    }))
  }

  return {
    ...data,
    range,
    courses
  }
}

function decorateGuardianGrades(data, user) {
  if (!data || !isGuardianSession(user)) return data
  const teachers = getGuardianTeachers(user)
  const mathTeacher = teachers[0] || {
    key: 'demo_math',
    name: '林老师',
    hidden: false
  }
  const items = (data.items || []).map((item) => ({
    ...item,
    teacher_key: item.teacher_key || mathTeacher.key,
    teacher_name:
      item.teacher_name ||
      (String(item.subject || '').indexOf('英语') >= 0 ? '张老师' : mathTeacher.name)
  }))

  if (
    user.demo_mode &&
    items.length &&
    !items.some((item) => String(item.subject || '').indexOf('英语') >= 0)
  ) {
    const refId = items[0].exam_id || items[0].id || 1
    items.push({
      id: refId,
      exam_id: refId,
      name: '初三英语阅读与完形阶段测',
      subject: '英语',
      exam_date: todayDateStr(),
      full_score: 100,
      score: 91,
      status: '已录入',
      knowledge: '完形上下文高频词组',
      reasons: '长难句从句指代理解',
      wrong_qs: '14, 22',
      teacher_key: 'demo_english',
      teacher_name: '张老师'
    })
  }

  return {
    ...data,
    items
  }
}

async function get(path) {
  const user = currentUser()
  const primaryData = await request('GET', path)
  if (!isGuardianSession(user)) {
    return primaryData
  }

  // 如果正式环境绑定了同一孩子的其他老师账号，自动并发拉取并合流
  const peers = storedPeerSessions().filter(
    (peer) => peer && peer.token && isSameChildProfile(peer, user)
  )

  if (path === '/api/home') {
    if (peers.length) {
      const peerResults = await Promise.all(
        peers.map((peer) =>
          requestWithAuth('GET', path, {}, peer.token)
            .then((res) => ({ peer, res }))
            .catch(() => null)
        )
      )
      peerResults.filter(Boolean).forEach(({ peer, res }) => {
        const key = 'peer:' + String(peer.choiceId || peer.teacherName || '')
        const tName = formatTeacherLabel(peer.teacherName, peer.subject)
        const extraCourses = ((res && res.courses) || []).map((c) => ({
          ...c,
          teacher_key: key,
          teacher_name: tName
        }))
        primaryData.courses = [...(primaryData.courses || []), ...extraCourses]
        const extraGrades = ((res && res.recent_grades) || []).map((g) => ({
          ...g,
          teacher_key: key,
          teacher_name: tName
        }))
        primaryData.recent_grades = [
          ...(primaryData.recent_grades || []),
          ...extraGrades
        ]
      })
    }
    return decorateGuardianHome(primaryData, user)
  }

  if (path.indexOf('/api/courses') === 0 && path.indexOf('/feedback') < 0) {
    if (peers.length) {
      const peerResults = await Promise.all(
        peers.map((peer) =>
          requestWithAuth('GET', path, {}, peer.token)
            .then((res) => ({ peer, res }))
            .catch(() => null)
        )
      )
      peerResults.filter(Boolean).forEach(({ peer, res }) => {
        const key = 'peer:' + String(peer.choiceId || peer.teacherName || '')
        const tName = formatTeacherLabel(peer.teacherName, peer.subject)
        const extraCourses = ((res && res.courses) || []).map((c) => ({
          ...c,
          teacher_key: key,
          teacher_name: tName
        }))
        primaryData.courses = [...(primaryData.courses || []), ...extraCourses]
      })
    }
    return decorateGuardianCourses(primaryData, user)
  }

  if (path === '/api/grades') {
    if (peers.length) {
      const peerResults = await Promise.all(
        peers.map((peer) =>
          requestWithAuth('GET', path, {}, peer.token)
            .then((res) => ({ peer, res }))
            .catch(() => null)
        )
      )
      peerResults.filter(Boolean).forEach(({ peer, res }) => {
        const key = 'peer:' + String(peer.choiceId || peer.teacherName || '')
        const tName = formatTeacherLabel(peer.teacherName, peer.subject)
        const extraItems = ((res && res.items) || []).map((item) => ({
          ...item,
          teacher_key: key,
          teacher_name: tName
        }))
        primaryData.items = [...(primaryData.items || []), ...extraItems]
      })
    }
    return decorateGuardianGrades(primaryData, user)
  }

  return primaryData
}

function post(path, data) {
  return request('POST', path, data)
}

function put(path, data) {
  return request('PUT', path, data)
}

function remove(path) {
  return request('DELETE', path)
}

function login(username, password) {
  return post('/api/auth/login', { username: username, password: password })
}

function wechatLogin(code) {
  return post('/api/auth/wechat', { code: code })
}

function registerWechatTeacher(bindTicket, displayName) {
  return post('/api/auth/wechat/register-teacher', {
    bind_ticket: bindTicket,
    display_name: String(displayName || '').trim()
  })
}

function demoLogin(role) {
  return post('/api/auth/demo', { role: role })
}

function selectWechatAccount(selectTicket, choiceId) {
  return post('/api/auth/wechat/select', {
    select_ticket: selectTicket,
    choice_id: choiceId
  })
}

async function syncSameChildWechatChoices(selectTicket, selectedChoiceId, allChoices) {
  const list = Array.isArray(allChoices) ? allChoices : []
  const chosen = list.find((c) => String(c.id) === String(selectedChoiceId))
  const chosenProfileId = Number((chosen && chosen.profile_id) || 0)
  if (!chosen || chosen.kind !== 'guardian' || chosenProfileId <= 0) {
    savePeerSessions([])
    return
  }
  const sameChildChoices = list.filter(
    (c) =>
      c.kind === 'guardian' &&
      String(c.id) !== String(selectedChoiceId) &&
      Number(c.profile_id || 0) === chosenProfileId
  )
  if (!sameChildChoices.length) {
    savePeerSessions([])
    return
  }
  const peers = []
  for (let i = 0; i < sameChildChoices.length; i += 1) {
    const item = sameChildChoices[i]
    try {
      const res = await selectWechatAccount(selectTicket, item.id)
      if (res && res.token && res.user) {
        const parts = String(item.subtitle || '').split('·').map((s) => s.trim())
        peers.push({
          choiceId: item.id,
          profileId: chosenProfileId,
          childName: chosen.title,
          teacherName:
            res.user.teacher_username || parts[parts.length - 1] || '任课老师',
          subject: '',
          token: res.token,
          user: res.user
        })
      }
    } catch (e) {
      // 忽略单个关联老师加载失败
    }
  }
  savePeerSessions(peers)
}

function previewGuardianInvite(bindTicket, code) {
  return post('/api/auth/wechat/invite/preview', {
    bind_ticket: bindTicket,
    code: code
  })
}

function acceptGuardianInvite(bindTicket, code, options) {
  const payload = {
    bind_ticket: bindTicket,
    code: code
  }
  const extra = options || {}
  if (extra.profileId) payload.profile_id = extra.profileId
  if (extra.createNew) payload.create_new = true
  return post('/api/auth/wechat/invite/accept', payload)
}

function mediaUrl(item) {
  const params = [
    'exam_id=' + encodeURIComponent(item.exam_id),
    'kind=' + encodeURIComponent(item.kind),
    'name=' + encodeURIComponent(item.name)
  ]
  if (item.student_id) {
    params.push('student_id=' + encodeURIComponent(item.student_id))
  }
  return apiBaseUrl() + '/api/media?' + params.join('&')
}

function downloadMedia(item) {
  return new Promise((resolve, reject) => {
    wx.downloadFile({
      url: mediaUrl(item),
      timeout: 30000,
      header: {
        Authorization: token() ? 'Bearer ' + token() : ''
      },
      success(res) {
        if (res.statusCode === 200) {
          resolve(res.tempFilePath)
        } else {
          reject(new Error('文件加载失败'))
        }
      },
      fail() {
        reject(new Error('文件加载失败，请检查网络'))
      }
    })
  })
}

function uploadFile(path, filePath, onProgress) {
  return new Promise((resolve, reject) => {
    wx.uploadFile({
      url: apiBaseUrl() + path,
      filePath,
      name: 'file',
      timeout: 60000,
      header: {
        Authorization: token() ? 'Bearer ' + token() : ''
      },
      onProgressUpdate(event) {
        if (typeof onProgress === 'function') {
          onProgress(Number(event.progress || 0))
        }
      },
      success(res) {
        let body = {}
        try {
          body = JSON.parse(res.data || '{}')
        } catch (error) {
          reject(new Error('服务器返回格式不正确'))
          return
        }
        if (res.statusCode >= 200 && res.statusCode < 300 && body.ok) {
          resolve(body.data)
          return
        }
        const message =
          (body.error && body.error.message) || '文件上传失败，请稍后重试'
        if (res.statusCode === 401) {
          appInstance().setSession('', null)
          wx.reLaunch({ url: '/pages/login/login' })
        }
        const requestError = new Error(message)
        requestError.statusCode = res.statusCode
        requestError.code = body.error && body.error.code
        reject(requestError)
      },
      fail() {
        reject(new Error('文件上传失败，请检查网络'))
      }
    })
  })
}

module.exports = {
  apiBaseUrl,
  request,
  get,
  post,
  put,
  remove,
  login,
  wechatLogin,
  registerWechatTeacher,
  demoLogin,
  selectWechatAccount,
  syncSameChildWechatChoices,
  getGuardianTeachers,
  setGuardianTeacherHidden,
  previewGuardianInvite,
  acceptGuardianInvite,
  mediaUrl,
  downloadMedia,
  uploadFile
}
