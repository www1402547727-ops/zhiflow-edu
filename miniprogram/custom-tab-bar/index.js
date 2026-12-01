Component({
  data: {
    selected: 0,
    tabs: [
      {
        pagePath: '/pages/home/home',
        text: '首页',
        icon: '/assets/icons/home.svg',
        activeIcon: '/assets/icons/home-active.svg'
      },
      {
        pagePath: '/pages/courses/courses',
        text: '课程',
        icon: '/assets/icons/courses.svg',
        activeIcon: '/assets/icons/courses-active.svg'
      },
      {
        pagePath: '/pages/grades/grades',
        text: '成绩',
        icon: '/assets/icons/grades.svg',
        activeIcon: '/assets/icons/grades-active.svg'
      },
      {
        pagePath: '/pages/mine/mine',
        text: '我的',
        icon: '/assets/icons/mine.svg',
        activeIcon: '/assets/icons/mine-active.svg'
      }
    ]
  },

  lifetimes: {
    detached() {
      if (this._switchTimer) clearTimeout(this._switchTimer)
      this._switchTimer = null
    }
  },

  methods: {
    switchTab(event) {
      const index = Number(event.currentTarget.dataset.index)
      const tab = this.data.tabs[index]
      if (!tab || index === this.data.selected) return
      this.setData({ selected: index })
      wx.switchTab({ url: tab.pagePath })
    }
  }
})
