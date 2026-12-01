function select(page, index) {
  if (!page || typeof page.getTabBar !== 'function') return
  const tabBar = page.getTabBar()
  const selected = Number(index)
  if (tabBar && tabBar.data && tabBar.data.selected !== selected) {
    tabBar.setData({ selected })
  } else if (tabBar && !tabBar.data) {
    tabBar.setData({ selected })
  }
  if (typeof page.setData !== 'function') return
  if (page._tabContentTimer) clearTimeout(page._tabContentTimer)
  page.setData({ tabContentEntering: true })
  page._tabContentTimer = setTimeout(() => {
    page.setData({ tabContentEntering: false })
    page._tabContentTimer = null
  }, 260)
}

module.exports = {
  select
}
