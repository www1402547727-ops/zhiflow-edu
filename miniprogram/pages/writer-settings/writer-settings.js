const pageShare = require('../../utils/page-share')
const api = require('../../utils/api')

Page({
  behaviors: [pageShare],
  data: {
    settings: {
      base_url: '',
      model_name: '',
      has_api_key: false,
      api_key_masked: ''
    },
    activePreset: '',
    baseUrl: '',
    apiKey: '',
    modelName: '',
    testing: false,
    savingSettings: false,
    templates: [],
    editingId: 0,
    tplName: '',
    tplBody: '',
    tplIsDefault: false,
    savingTemplate: false
  },

  onLoad() {
    const app = getApp()
    const user = app.globalData.user || {}
    if (!app.globalData.token || user.role !== 'teacher') {
      wx.showToast({ title: '只有老师可以配置接口与模板', icon: 'none' })
      setTimeout(() => wx.navigateBack(), 500)
      return
    }
    this.loadAll()
  },

  async loadAll() {
    try {
      const [cfgRes, tplRes] = await Promise.all([
        api.get('/api/teacher/writer-settings'),
        api.get('/api/feedback/templates')
      ])
      const settings = (cfgRes && cfgRes.settings) || {}
      const templates = (tplRes && tplRes.templates) || []
      const first = templates[0] || null
      this.setData({
        settings,
        baseUrl: settings.base_url || '',
        modelName: settings.model_name || '',
        templates,
        editingId: first ? first.id : 0,
        tplName: first ? first.name : '',
        tplBody: first ? first.prompt_body : '',
        tplIsDefault: first ? Boolean(first.is_default) : false
      })
    } catch (error) {
      wx.showToast({
        title: error.message || '加载配置失败',
        icon: 'none'
      })
    }
  },

  applyPreset(event) {
    const preset = event.currentTarget.dataset.preset
    let baseUrl = this.data.baseUrl
    let modelName = this.data.modelName
    if (preset === 'relay') {
      baseUrl = 'https://你的中转域名/v1'
      modelName = 'gpt-4o'
    } else if (preset === 'qwen') {
      baseUrl = 'https://dashscope.aliyuncs.com/compatible-mode/v1'
      modelName = 'qwen-vl-max'
    } else if (preset === 'deepseek') {
      baseUrl = 'https://api.deepseek.com/v1'
      modelName = 'deepseek-chat'
    }
    if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
    this.setData({ activePreset: preset, baseUrl, modelName })
  },

  onBaseUrlInput(e) {
    this.setData({ baseUrl: e.detail.value })
  },

  onApiKeyInput(e) {
    this.setData({ apiKey: e.detail.value })
  },

  onModelNameInput(e) {
    this.setData({ modelName: e.detail.value })
  },

  async saveSettings() {
    if (this.data.savingSettings) return
    const baseUrl = String(this.data.baseUrl || '').trim()
    const modelName = String(this.data.modelName || '').trim()
    const apiKey = String(this.data.apiKey || '').trim()
    if (!baseUrl || !modelName) {
      wx.showToast({ title: '请填写接口地址和模型名称', icon: 'none' })
      return
    }
    if (!apiKey && !this.data.settings.has_api_key) {
      wx.showToast({ title: '请填写你的 API Key', icon: 'none' })
      return
    }
    this.setData({ savingSettings: true })
    try {
      const data = await api.put('/api/teacher/writer-settings', {
        base_url: baseUrl,
        api_key: apiKey,
        model_name: modelName
      })
      this.setData({
        settings: data.settings || {},
        apiKey: ''
      })
      wx.showToast({ title: '个人接口配置已保存', icon: 'none' })
    } catch (error) {
      wx.showToast({ title: error.message || '保存失败', icon: 'none' })
    } finally {
      this.setData({ savingSettings: false })
    }
  },

  async testSettings() {
    if (this.data.testing) return
    this.setData({ testing: true })
    try {
      const res = await api.post('/api/teacher/writer-settings/test', {
        base_url: String(this.data.baseUrl || '').trim(),
        api_key: String(this.data.apiKey || '').trim(),
        model_name: String(this.data.modelName || '').trim()
      })
      wx.showToast({
        title: '连接成功（' + (res.latency_ms || 0) + 'ms）',
        icon: 'none'
      })
    } catch (error) {
      wx.showToast({ title: error.message || '连接测试失败', icon: 'none' })
    } finally {
      this.setData({ testing: false })
    }
  },

  selectTemplate(event) {
    const id = Number(event.currentTarget.dataset.id || 0)
    const target = (this.data.templates || []).find((item) => item.id === id)
    if (!target) return
    this.setData({
      editingId: target.id,
      tplName: target.name,
      tplBody: target.prompt_body,
      tplIsDefault: Boolean(target.is_default)
    })
  },

  startNewTemplate() {
    if (wx.vibrateShort) wx.vibrateShort({ type: 'light' })
    this.setData({
      editingId: 0,
      tplName: '',
      tplBody:
        '请生成{{学生姓名}}第{{课次}}次{{科目}}课后反馈，包含：【本节核心内容】【课堂表现】【课后建议】三个板块。',
      tplIsDefault: false
    })
  },

  onTplNameInput(e) {
    this.setData({ tplName: e.detail.value })
  },

  onTplBodyInput(e) {
    this.setData({ tplBody: e.detail.value })
  },

  insertVar(event) {
    const key = String(event.currentTarget.dataset.key || '')
    const map = {
      lesson: '{{课次}}',
      student: '{{学生姓名}}',
      subject: '{{科目}}',
      date: '{{日期}}'
    }
    const token = map[key] || ''
    const current = String(this.data.tplBody || '')
    this.setData({ tplBody: current + token })
  },

  toggleTplDefault() {
    this.setData({ tplIsDefault: !this.data.tplIsDefault })
  },

  async saveTemplate() {
    if (this.data.savingTemplate) return
    const name = String(this.data.tplName || '').trim()
    const promptBody = String(this.data.tplBody || '').trim()
    if (!name || !promptBody) {
      wx.showToast({ title: '请填写模板名称和内容', icon: 'none' })
      return
    }
    this.setData({ savingTemplate: true })
    try {
      const payload = {
        name,
        prompt_body: promptBody,
        is_default: this.data.tplIsDefault
      }
      const data = this.data.editingId
        ? await api.put('/api/feedback/templates/' + this.data.editingId, payload)
        : await api.post('/api/feedback/templates', payload)
      const templates = data.templates || []
      const saved = data.template || templates[0] || null
      this.setData({
        templates,
        editingId: saved ? saved.id : 0,
        tplName: saved ? saved.name : '',
        tplBody: saved ? saved.prompt_body : '',
        tplIsDefault: saved ? Boolean(saved.is_default) : false
      })
      wx.showToast({ title: '模板已保存', icon: 'none' })
    } catch (error) {
      wx.showToast({ title: error.message || '保存模板失败', icon: 'none' })
    } finally {
      this.setData({ savingTemplate: false })
    }
  },

  async deleteTemplate(event) {
    const id = Number(event.currentTarget.dataset.id || 0)
    if (!id) return
    wx.showModal({
      title: '删除模板',
      content: '确认删除这条反馈模板吗？',
      confirmColor: '#be3a3a',
      success: async (res) => {
        if (!res.confirm) return
        try {
          const data = await api.remove('/api/feedback/templates/' + id)
          const templates = data.templates || []
          const first = templates[0] || null
          this.setData({
            templates,
            editingId: first ? first.id : 0,
            tplName: first ? first.name : '',
            tplBody: first ? first.prompt_body : '',
            tplIsDefault: first ? Boolean(first.is_default) : false
          })
          wx.showToast({ title: '已删除', icon: 'none' })
        } catch (error) {
          wx.showToast({ title: error.message || '删除失败', icon: 'none' })
        }
      }
    })
  }
})
