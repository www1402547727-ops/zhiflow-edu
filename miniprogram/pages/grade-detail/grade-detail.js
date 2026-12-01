const pageShare = require('../../utils/page-share')

const api = require('../../utils/api')
const { withDemoMedia } = require('../../utils/demo-media')
const format = require('../../utils/format')

Page({
  behaviors: [pageShare],
  data: {
    id: null,
    isTeacher: false,
    isGuardian: false,
    demoMode: false,
    canUploadSheet: false,
    guardianStudentId: null,
    guardianRemainingSheets: 8,
    loaded: false,
    error: '',
    exam: {},
    students: [],
    summary: {},
    media: [],
    activeStudentIndex: -1,
    expandedSheetStudentIndex: -1,
    uploadQueue: [],
    uploading: false
  },

  onLoad(options) {
    const app = getApp()
    if (!app.globalData.token) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    const user = app.globalData.user || {}
    const isGuardian =
      user.role === 'student' && user.login_method === 'wechat_guardian'
    this.setData({
      id: Number(options.id),
      isTeacher: user.role === 'teacher',
      isGuardian,
      demoMode: Boolean(user.demo_mode),
      canUploadSheet: isGuardian && !user.demo_mode,
      guardianStudentId: isGuardian ? Number(user.student_id || 0) : null
    })
    this.load()
  },

  async load() {
    try {
      const data = await api.get('/api/grades/' + this.data.id)
      if (this.data.isTeacher) {
        const students = (data.students || []).map((item, index) => {
          const studentMedia = this.data.demoMode
            ? withDemoMedia(item.media || [], ['sheet'], {
                examId: data.exam.id,
                studentId: item.id
              })
            : item.media || []
          const media = this.prepareInlineMedia(studentMedia).filter(
            (mediaItem) => mediaItem.kind === 'sheet'
          )
          return {
            ...item,
            initials: format.initials(item.name),
            classesText: (item.classes || []).join('、'),
            hasScore: item.score !== null && item.score !== undefined,
            mediaGroup: 'students[' + index + '].media',
            media
          }
        })
        const examMedia = this.data.demoMode
          ? withDemoMedia(data.media || [], ['paper'], {
              examId: data.exam.id
            })
          : data.media || []
        const media = this.prepareInlineMedia(examMedia)
        this.setData({
          loaded: true,
          exam: data.exam,
          students,
          summary: data.summary || {},
          media
        }, () => {
          this.loadInlineMediaGroup('media', media)
          const activeIndex = this.data.activeStudentIndex
          if (
            activeIndex >= 0 &&
            students[activeIndex] &&
            this.data.expandedSheetStudentIndex === activeIndex
          ) {
            this.loadInlineMediaGroup(
              students[activeIndex].mediaGroup,
              students[activeIndex].media
            )
          }
        })
      } else {
        const exam = { ...data.exam }
        exam.has_score =
          exam.score !== null &&
          exam.score !== undefined &&
          Number(exam.full_score) > 0
        if (exam.has_score) {
          exam.score_rate = Math.round((Number(exam.score) / Number(exam.full_score)) * 1000) / 10
        }
        const examMedia = this.data.demoMode
          ? withDemoMedia(data.exam.media || [], ['paper', 'sheet'], {
              examId: data.exam.id,
              studentId: this.data.guardianStudentId
            })
          : data.exam.media || []
        const media = this.prepareInlineMedia(examMedia)
        this.setData({
          loaded: true,
          exam,
          media,
          guardianRemainingSheets: 8 - this.countMediaSheets(media)
        }, () => {
          this.loadInlineMediaGroup('media', media)
        })
      }
      wx.setNavigationBarTitle({ title: data.exam.name || '成绩详情' })
    } catch (error) {
      this.setData({ loaded: true, error: error.message || '加载失败' })
    }
  },

  toggleStudent(event) {
    const index = Number(event.currentTarget.dataset.index)
    const opening = this.data.activeStudentIndex !== index
    this.setData({
      activeStudentIndex: opening ? index : -1,
      expandedSheetStudentIndex: -1
    })
  },

  toggleStudentSheets(event) {
    const index = Number(event.currentTarget.dataset.index)
    const opening = this.data.expandedSheetStudentIndex !== index
    this.setData(
      { expandedSheetStudentIndex: opening ? index : -1 },
      () => {
        const student = this.data.students[index]
        if (opening && student) {
          this.loadInlineMediaGroup(student.mediaGroup, student.media)
        }
      }
    )
  },

  openEdit(event) {
    wx.navigateTo({
      url:
        '/pages/grade-entry/grade-entry?examId=' +
        this.data.id +
        '&studentId=' +
        event.currentTarget.dataset.student
    })
  },

  openBatchEntry() {
    wx.navigateTo({
      url: '/pages/grade-batch/grade-batch?id=' + this.data.id
    })
  },

  chooseUpload(event) {
    if (this.data.isGuardian) {
      this.chooseGuardianSheet()
      return
    }
    const kind = event.currentTarget.dataset.kind
    const studentId = event.currentTarget.dataset.student
      ? Number(event.currentTarget.dataset.student)
      : null
    const remainingSheets =
      kind === 'sheet' ? 8 - this.countStudentSheets(studentId) : 9
    if (kind === 'sheet' && remainingSheets <= 0) {
      wx.showToast({ title: '每场考试最多 8 张答题卡', icon: 'none' })
      return
    }
    wx.showActionSheet({
      itemList: [
        kind === 'sheet'
          ? '选择图片（还可上传 ' + remainingSheets + ' 张）'
          : '选择图片（单次最多 9 张）',
        '选择微信聊天中的 PDF 或图片'
      ],
      success: (choice) => {
        if (choice.tapIndex === 0) {
          const count = kind === 'sheet' ? Math.min(9, remainingSheets) : 9
          wx.chooseMedia({
            count,
            mediaType: ['image'],
            sourceType: ['camera', 'album'],
            success: (result) => {
              const files = (result.tempFiles || [])
                .slice(0, count)
                .map((file, index) => ({
                  name: '图片 ' + (index + 1) + '.jpg',
                  path: file.tempFilePath,
                  shouldCompress: true
                }))
              this.startUploadBatch(kind, studentId, files)
            }
          })
          return
        }
        wx.chooseMessageFile({
          count: kind === 'sheet' ? remainingSheets : 9,
          type: 'file',
          extension: ['jpg', 'jpeg', 'png', 'pdf'],
          success: (result) => {
            const files = (result.tempFiles || []).map((file) => ({
              name: file.name || '上传文件',
              path: file.path,
              shouldCompress: /\.(?:jpe?g|png)$/i.test(
                file.name || file.path || ''
              )
            }))
            this.startUploadBatch(kind, studentId, files)
          }
        })
      }
    })
  },

  chooseGuardianSheet() {
    if (!this.data.canUploadSheet || !this.data.guardianStudentId) {
      wx.showToast({ title: '体验模式只能查看', icon: 'none' })
      return
    }
    const remaining = 8 - this.countStudentSheets(this.data.guardianStudentId)
    if (remaining <= 0) {
      wx.showToast({ title: '每场考试最多 8 张答题卡', icon: 'none' })
      return
    }
    wx.chooseMedia({
      count: Math.min(9, remaining),
      mediaType: ['image'],
      sourceType: ['camera', 'album'],
      success: (result) => {
        const files = (result.tempFiles || [])
          .slice(0, Math.min(9, remaining))
          .map((file, index) => ({
            name: '答题卡 ' + (index + 1) + '.jpg',
            path: file.tempFilePath,
            shouldCompress: true
          }))
        this.startUploadBatch('sheet', this.data.guardianStudentId, files)
      }
    })
  },

  countMediaSheets(media) {
    return ((media || []).filter((item) => item.kind === 'sheet')).length
  },

  countStudentSheets(studentId) {
    if (!this.data.isTeacher) {
      return this.countMediaSheets(this.data.media)
    }
    const student = this.data.students.find(
      (item) => Number(item.id) === Number(studentId)
    )
    return ((student && student.media) || []).filter(
      (item) => item.kind === 'sheet'
    ).length
  },

  startUploadBatch(kind, studentId, files) {
    if (this.data.uploading || !files.length) return
    if (
      this.data.isGuardian &&
      (kind !== 'sheet' ||
        Number(studentId) !== Number(this.data.guardianStudentId))
    ) {
      wx.showToast({ title: '只能给自己绑定的孩子上传答题卡', icon: 'none' })
      return
    }
    if (kind === 'sheet') {
      const remaining = 8 - this.countStudentSheets(studentId)
      if (files.length > remaining) {
        wx.showToast({
          title: '本次最多还能上传 ' + Math.max(0, remaining) + ' 张',
          icon: 'none'
        })
        return
      }
    }
    const timestamp = Date.now()
    const uploadQueue = files.map((file, index) => ({
      id: timestamp + '_' + index,
      kind,
      studentId,
      name: file.name,
      path: file.path,
      compressedPath: '',
      shouldCompress: Boolean(file.shouldCompress),
      status: 'pending',
      statusLabel: '等待上传',
      progress: 0,
      progressScale: 0,
      error: ''
    }))
    this._lastProgressAt = {}
    this.setData({ uploadQueue, uploading: true }, () => this.processUploadQueue())
  },

  async processUploadQueue() {
    for (let index = 0; index < this.data.uploadQueue.length; index += 1) {
      const item = this.data.uploadQueue[index]
      if (!item || item.status !== 'pending') continue
      this.updateUploadItem(item.id, {
        status: 'uploading',
        statusLabel: item.shouldCompress ? '正在压缩' : '正在上传',
        error: ''
      })
      try {
        let uploadPath = item.compressedPath || item.path
        if (item.shouldCompress && !item.compressedPath) {
          uploadPath = await this.compressImage(item.path)
          this.updateUploadItem(item.id, {
            compressedPath: uploadPath,
            statusLabel: '正在上传'
          })
        }
        let path =
          '/api/uploads?kind=' +
          encodeURIComponent(item.kind) +
          '&exam_id=' +
          this.data.id
        if (item.studentId) path += '&student_id=' + item.studentId
        const uploaded = await api.uploadFile(path, uploadPath, (progress) => {
          this.updateUploadProgress(item.id, progress)
        })
        this.updateUploadItem(item.id, {
          status: 'success',
          statusLabel: uploaded.security_message || '上传完成',
          progress: 100,
          progressScale: 1,
          error: ''
        })
      } catch (error) {
        this.updateUploadItem(item.id, {
          status: 'failed',
          statusLabel: '上传失败',
          error: error.message || '请重试'
        })
      }
    }
    this.setData({ uploading: false })
    await this.load()
  },

  updateUploadItem(id, patch) {
    const uploadQueue = this.data.uploadQueue.map((item) =>
      item.id === id ? { ...item, ...patch } : item
    )
    this.setData({ uploadQueue })
  },

  updateUploadProgress(id, progress) {
    const value = Math.max(0, Math.min(99, Number(progress || 0)))
    const now = Date.now()
    const previous = (this._lastProgressAt && this._lastProgressAt[id]) || 0
    if (value < 99 && now - previous < 120) return
    this._lastProgressAt = this._lastProgressAt || {}
    this._lastProgressAt[id] = now
    this.updateUploadItem(id, {
      progress: value,
      progressScale: value / 100,
      statusLabel: '正在上传 ' + value + '%'
    })
  },

  retryFailedUploads() {
    if (this.data.uploading) return
    const hasFailed = this.data.uploadQueue.some(
      (item) => item.status === 'failed'
    )
    if (!hasFailed) return
    const uploadQueue = this.data.uploadQueue.map((item) =>
      item.status === 'failed'
        ? {
            ...item,
            status: 'pending',
            statusLabel: '等待重试',
            progress: 0,
            progressScale: 0,
            error: ''
          }
        : item
    )
    this.setData({ uploadQueue, uploading: true }, () => this.processUploadQueue())
  },

  closeUploadQueue() {
    if (this.data.uploading) return
    this.setData({ uploadQueue: [] })
  },

  compressImage(filePath) {
    return new Promise((resolve, reject) => {
      wx.compressImage({
        src: filePath,
        quality: 82,
        success(result) {
          resolve(result.tempFilePath || filePath)
        },
        fail() {
          // 部分基础库不支持压缩参数时，仍上传原图；后端还有 20MB 硬限制。
          resolve(filePath)
        }
      })
    })
  },

  deleteMedia(event) {
    const item = {
      name: event.currentTarget.dataset.name,
      kind: event.currentTarget.dataset.kind,
      exam_id: event.currentTarget.dataset.exam,
      student_id: event.currentTarget.dataset.student || null
    }
    wx.showModal({
      title: '删除文件',
      content: '删除后学生端也将无法再查看这个文件。',
      confirmText: '删除',
      confirmColor: '#b33b3b',
      success: async (result) => {
        if (!result.confirm) return
        let path =
          '/api/uploads?kind=' +
          encodeURIComponent(item.kind) +
          '&exam_id=' +
          item.exam_id +
          '&name=' +
          encodeURIComponent(item.name)
        if (item.student_id) path += '&student_id=' + item.student_id
        try {
          await api.remove(path)
          wx.showToast({ title: '已删除', icon: 'success' })
          this.load()
        } catch (error) {
          wx.showToast({ title: error.message || '删除失败', icon: 'none' })
        }
      }
    })
  },

  mediaCacheKey(item) {
    return [
      item.name || '',
      item.kind || '',
      item.exam_id || '',
      item.student_id || '',
      item.security_status || ''
    ].join('|')
  },

  prepareInlineMedia(items) {
    const cache = this._mediaPreviewCache || {}
    return (items || []).map((item) => {
      const isImage = /\.(?:jpe?g|png)$/i.test(item.name || '')
      const baseLabel = item.kind === 'sheet' ? '答题卡' : '试卷'
      const key = this.mediaCacheKey(item)
      // 兼容尚未部署文件安全检测的旧后端：缺少字段时仍允许直接查看。
      const canView = item.can_view !== false
      const previewPath = item.preview_path || cache[key] || ''
      return {
        ...item,
        can_view: canView,
        is_image: isImage,
        display_label: baseLabel + (isImage ? '照片' : ' PDF'),
        preview_path: previewPath,
        preview_loading: isImage && !previewPath && canView,
        preview_failed: false
      }
    })
  },

  getInlineMediaPreview(item) {
    const key = this.mediaCacheKey(item)
    this._mediaPreviewCache = this._mediaPreviewCache || {}
    this._mediaPreviewDownloads = this._mediaPreviewDownloads || {}
    if (this._mediaPreviewCache[key]) {
      return Promise.resolve(this._mediaPreviewCache[key])
    }
    if (this._mediaPreviewDownloads[key]) {
      return this._mediaPreviewDownloads[key]
    }
    const task = api.downloadMedia(item)
      .then((path) => {
        this._mediaPreviewCache[key] = path
        return path
      })
      .finally(() => {
        delete this._mediaPreviewDownloads[key]
      })
    this._mediaPreviewDownloads[key] = task
    return task
  },

  updateMediaGroupItem(groupPath, index, patch) {
    const data = {}
    Object.keys(patch).forEach((key) => {
      data[groupPath + '[' + index + '].' + key] = patch[key]
    })
    this.setData(data)
  },

  resolveMediaGroup(groupPath) {
    if (groupPath === 'media') {
      return this.data.media || []
    }
    const match = /^students\[(\d+)\]\.media$/.exec(groupPath || '')
    if (!match) return []
    const student = this.data.students[Number(match[1])]
    return (student && student.media) || []
  },

  async loadInlineMediaItem(groupPath, index, item) {
    if (!item || !item.is_image || !item.can_view || item.preview_path) return
    this.updateMediaGroupItem(groupPath, index, {
      preview_loading: true,
      preview_failed: false
    })
    try {
      const path = await this.getInlineMediaPreview(item)
      this.updateMediaGroupItem(groupPath, index, {
        preview_path: path,
        preview_loading: false,
        preview_failed: false
      })
    } catch (error) {
      this.updateMediaGroupItem(groupPath, index, {
        preview_path: '',
        preview_loading: false,
        preview_failed: true
      })
    }
  },

  async loadInlineMediaGroup(groupPath, items) {
    const media = items || []
    const pending = media.filter(
      (item) => item && item.is_image && item.can_view && !item.preview_path
    )
    if (!pending.length) return

    let cursor = 0
    const worker = async () => {
      while (cursor < media.length) {
        const index = cursor
        cursor += 1
        const item = media[index]
        if (!item || !item.is_image || !item.can_view || item.preview_path) {
          continue
        }
        await this.loadInlineMediaItem(groupPath, index, item)
      }
    }
    const workers = Array.from(
      { length: Math.min(3, pending.length) },
      () => worker()
    )
    await Promise.all(workers)
  },

  previewInlineMedia(event) {
    const groupPath = event.currentTarget.dataset.group
    const index = Number(event.currentTarget.dataset.index)
    const media = this.resolveMediaGroup(groupPath)
    const current = media[index] && media[index].preview_path
    const urls = media
      .filter((item) => item && item.is_image && item.preview_path)
      .map((item) => item.preview_path)
    if (!current || !urls.length) return
    wx.previewImage({ current, urls })
  },

  retryInlineMedia(event) {
    const groupPath = event.currentTarget.dataset.group
    const index = Number(event.currentTarget.dataset.index)
    const item = this.resolveMediaGroup(groupPath)[index]
    if (!item) return
    const key = this.mediaCacheKey(item)
    if (this._mediaPreviewCache) delete this._mediaPreviewCache[key]
    this.updateMediaGroupItem(groupPath, index, {
      preview_path: '',
      preview_loading: false,
      preview_failed: false
    })
    this.loadInlineMediaItem(groupPath, index, item)
  },

  inlineMediaError(event) {
    const groupPath = event.currentTarget.dataset.group
    const index = Number(event.currentTarget.dataset.index)
    const item = this.resolveMediaGroup(groupPath)[index]
    if (item && this._mediaPreviewCache) {
      delete this._mediaPreviewCache[this.mediaCacheKey(item)]
    }
    this.updateMediaGroupItem(groupPath, index, {
      preview_path: '',
      preview_loading: false,
      preview_failed: true
    })
  },

  async openMedia(event) {
    if (String(event.currentTarget.dataset.canview) === 'false') {
      wx.showToast({
        title: event.currentTarget.dataset.security || '文件暂时不可查看',
        icon: 'none'
      })
      return
    }
    const item = {
      name: event.currentTarget.dataset.name,
      kind: event.currentTarget.dataset.kind,
      exam_id: event.currentTarget.dataset.exam,
      student_id: event.currentTarget.dataset.student || null
    }
    wx.showLoading({ title: '加载文件中' })
    try {
      const path = await api.downloadMedia(item)
      wx.hideLoading()
      if (/\.pdf$/i.test(item.name)) {
        wx.openDocument({
          filePath: path,
          showMenu: true,
          fail() {
            wx.showToast({ title: 'PDF 打开失败', icon: 'none' })
          }
        })
      } else {
        wx.previewImage({ current: path, urls: [path] })
      }
    } catch (error) {
      wx.hideLoading()
      wx.showToast({ title: error.message || '文件加载失败', icon: 'none' })
    }
  },

  openMediaReview() {
    wx.navigateTo({ url: '/pages/media-review/media-review' })
  }
})
