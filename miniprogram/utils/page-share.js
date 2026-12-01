const genericShare = {
  title: 'ZhiFlow 知序',
  path: '/pages/login/login?from=share',
  imageUrl: '/assets/share-cover.png'
}

module.exports = Behavior({
  lifetimes: {
    attached() {
      if (wx.showShareMenu) {
        wx.showShareMenu({
          menus: ['shareAppMessage']
        })
      }
    }
  },
  methods: {
    onShareAppMessage() {
      return genericShare
    }
  }
})
