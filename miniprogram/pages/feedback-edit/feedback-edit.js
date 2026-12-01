const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')

Page({
  behaviors: [pageShare],
  data: {
    courseId: 0,
    course: null,
    feedback: null,
    content: '',
    status: 'draft',
    loading: true,
    saving: false,
    generating: false,
    charCount: 0,
    error: '',
    templates: [],
    selectedTemplateId: 0,
    photos: [],
    notes: ''
  },

  onLoad(options) {
    const app = getApp()
    const user = app.globalData.user || {}
    if (!app.globalData.token || user.role !== 'teacher') {
      wx.showToast({ title: '只有老师可以填写课堂反馈', icon: 'none' })
      setTimeout(() => wx.navigateBack(), 500)
      return
    }
    this.setData({ courseId: Number(options.courseId || 0) })
    this.load()
  },

  onShow() {
    if (this.data.courseId && !this.data.loading) {
      this.loadTemplates()
    }
  },

  async loadTemplates() {
    try {
      const tplRes = await api.get('/api/feedback/templates')
      const templates = (tplRes && tplRes.templates) || []
      const current = this.data.selectedTemplateId
      const valid = templates.some((t) => t.id === current)
      const def = templates.find((t) => t.is_default) || templates[0]
      this.setData({
        templates,
        selectedTemplateId: valid ? current : def ? def.id : 0
      })
    } catch (e) {
      // 忽略模板加载错误
    }
  },

  async load() {
    if (!this.data.courseId) {
      this.setData({ loading: false, error: '课程编号无效' })
      return
    }
    this.setData({ loading: true, error: '' })
    try {
      const [data, tplRes] = await Promise.all([
        api.get('/api/courses/' + this.data.courseId + '/feedback'),
        api.get('/api/feedback/templates').catch(() => ({ templates: [] }))
      ])
      const feedback = data.feedback
      const content = feedback ? feedback.content || '' : ''
      const templates = (tplRes && tplRes.templates) || []
      const def = templates.find((t) => t.is_default) || templates[0]
      this.setData({
        course: data.course,
        feedback,
        content,
        status: feedback ? feedback.status : 'draft',
        charCount: content.length,
        templates,
        selectedTemplateId: def ? def.id : 0,
        loading: false
      })
    } catch (error) {
      this.setData({
        loading: false,
        error: error.message || '课堂反馈加载失败'
      })
    }
  },

  openWriterSettings() {
    wx.navigateTo({ url: '/pages/writer-settings/writer-settings' })
  },

  selectTemplate(event) {
    const id = Number(event.currentTarget.dataset.id || 0)
    if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
    this.setData({ selectedTemplateId: id })
  },

  onNotesInput(event) {
    this.setData({ notes: String(event.detail.value || '') })
  },

  choosePhotos() {
    const remain = 3 - (this.data.photos || []).length
    if (remain <= 0) return
    wx.chooseMedia({
      count: remain,
      mediaType: ['image'],
      sourceType: ['camera', 'album'],
      sizeType: ['compressed'],
      success: (res) => {
        const files = (res && res.tempFiles) || []
        const fs = wx.getFileSystemManager()
        const added = []
        files.forEach((f) => {
          const filePath = f.tempFilePath
          if (!filePath) return
          try {
            const b64 = fs.readFileSync(filePath, 'base64')
            const ext = /\.png$/i.test(filePath) ? 'png' : 'jpeg'
            added.push({
              path: filePath,
              dataUrl: 'data:image/' + ext + ';base64,' + b64
            })
          } catch (e) {
            // 忽略单张读取失败
          }
        })
        if (added.length) {
          this.setData({
            photos: (this.data.photos || []).concat(added).slice(0, 3),
            error: ''
          })
        }
      }
    })
  },

  removePhoto(event) {
    const idx = Number(event.currentTarget.dataset.index)
    const next = (this.data.photos || []).filter((_, i) => i !== idx)
    this.setData({ photos: next })
  },

  async generateFeedback() {
    if (this.data.generating || !this.data.course) return
    const notes = String(this.data.notes || '').trim()
    const images = (this.data.photos || []).map((p) => p.dataUrl).filter(Boolean)
    if (!notes && !images.length) {
      this.setData({ error: '请先上传课堂照片或填写几句课堂要点' })
      return
    }
    this.setData({ generating: true, error: '' })
    try {
      const data = await api.post(
        '/api/courses/' + this.data.courseId + '/feedback/generate',
        {
          template_id: this.data.selectedTemplateId || null,
          notes,
          images
        }
      )
      const generated = String((data && data.content) || '')
      if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
      this.setData({
        content: generated,
        charCount: generated.length
      })
      wx.showToast({
        title:
          '已按模板生成（第 ' +
          (data.lesson_number || (this.data.course && this.data.course.lesson_number) || 1) +
          ' 次课）',
        icon: 'none'
      })
    } catch (error) {
      const msg = error.message || '生成失败'
      this.setData({ error: msg })
      if (/配置|API Key/i.test(msg)) {
        wx.showModal({
          title: '尚未配置撰写接口',
          content: '需要先在「我的 → 接口与反馈模板配置」里填写你自己的接口地址、API Key 和模型名称。',
          confirmText: '去配置',
          confirmColor: '#0f6b58',
          success: (res) => {
            if (res.confirm) this.openWriterSettings()
          }
        })
      }
    } finally {
      this.setData({ generating: false })
    }
  },

  onInput(event) {
    const content = String(event.detail.value || '')
    this.setData({
      content,
      charCount: content.length,
      error: ''
    })
  },

  insertTemplate(event) {
    const kind = event.currentTarget.dataset.kind
    const subject = (this.data.course && this.data.course.subject) || '本科目'
    const lessonNo =
      (this.data.course && this.data.course.lesson_number) || 1
    const templates = {
      daily:
        '【第 ' +
        lessonNo +
        ' 次' +
        subject +
        '课后反馈】\n\n【今日授课内容】\n已完成' +
        subject +
        '核心知识点讲解与课堂例题演练。\n\n【课堂表现与亮点】\n听课专注，课堂随堂练习完成度较好，重点题型思路清晰。\n\n【课后巩固与作业】\n1. 整理本节错题与笔记；\n2. 按时完成课后针对性练习。',
      one:
        '【第 ' +
        lessonNo +
        ' 次一对一突破专题】\n\n针对' +
        subject +
        '薄弱环节进行了专项梳理与变式训练。\n\n【掌握情况诊断】\n基础方法已掌握，复杂条件下的审题与步骤规范性仍需强化。\n\n【下阶段提分计划】\n下节课将继续巩固综合题型，请课后独立完成配套巩固题。',
      exam:
        '【第 ' +
        lessonNo +
        ' 次考前重点梳理】\n\n系统盘点了' +
        subject +
        '高频考点与必拿分题型。\n\n【易错题型提醒】\n注意审题圈画关键条件，避免计算与跳步失分。\n\n【应试建议】\n先易后难合理分配时间，保持平稳心态发挥出正常水平。'
    }
    const tpl = templates[kind] || templates.daily
    const current = String(this.data.content || '').trim()
    const nextContent = current ? current + '\n\n' + tpl : tpl
    if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
    this.setData({
      content: nextContent,
      charCount: nextContent.length,
      error: ''
    })
  },

  async save(status) {
    if (this.data.saving || !this.data.course) return
    if (!this.data.content.trim()) {
      this.setData({ error: '请先填写课堂反馈内容' })
      return
    }
    this.setData({ saving: true, error: '' })
    try {
      const data = await api.put(
        '/api/courses/' + this.data.courseId + '/feedback',
        {
          content: this.data.content,
          status
        }
      )
      this.setData({
        feedback: data.feedback,
        status: data.feedback.status,
        course: data.course
      })
      wx.showToast({
        title: status === 'published' ? '已发布给家长' : '草稿已保存',
        icon: 'none'
      })
      setTimeout(() => {
        if (status === 'published') {
          wx.redirectTo({
            url:
              '/pages/feedback-detail/feedback-detail?courseId=' +
              this.data.courseId
          })
          return
        }
        wx.navigateBack()
      }, 500)
    } catch (error) {
      this.setData({ error: error.message || '保存失败' })
    } finally {
      this.setData({ saving: false })
    }
  },

  saveDraft() {
    this.save('draft')
  },

  publish() {
    if (this.data.saving || !this.data.course) return
    if (!this.data.content.trim()) {
      this.setData({ error: '请先填写课堂反馈内容' })
      return
    }
    const alreadyPublished =
      this.data.feedback && this.data.feedback.status === 'published'
    wx.showModal({
      title: alreadyPublished ? '保存修改' : '发布课堂反馈',
      content: alreadyPublished
        ? '修改后，已绑定的家长会立即看到新内容。'
        : this.data.course.target_type === '班级'
          ? '发布后，这节课当时在班的学生家长可以查看。'
          : '发布后，该学生的家长可以查看。',
      confirmText: alreadyPublished ? '保存修改' : '确认发布',
      confirmColor: '#177A4B',
      success: (result) => {
        if (result.confirm) this.save('published')
      }
    })
  }
})
