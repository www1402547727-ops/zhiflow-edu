function easeOutCubic(progress) {
  return 1 - Math.pow(1 - progress, 3)
}

function stop(page, key) {
  if (!page || !page._countUpTimers || !page._countUpTimers[key]) return
  clearInterval(page._countUpTimers[key])
  delete page._countUpTimers[key]
}

function stopAll(page) {
  if (!page || !page._countUpTimers) return
  Object.keys(page._countUpTimers).forEach((key) => stop(page, key))
}

function run(page, key, target, duration, precision, from) {
  if (!page || typeof page.setData !== 'function') return
  const places = Math.max(0, Math.min(2, Number(precision) || 0))
  const factor = Math.pow(10, places)
  const finalValue =
    Math.round(Math.max(0, Number(target) || 0) * factor) / factor
  const currentValue = Number(page.data && page.data[key])
  const explicitStart = Number(from)
  const startValue = Number.isFinite(explicitStart)
    ? explicitStart
    : Number.isFinite(currentValue)
      ? currentValue
      : 0
  page._countUpTimers = page._countUpTimers || {}
  stop(page, key)
  if (startValue === finalValue) {
    page.setData({ [key]: finalValue })
    return
  }

  const total = Number(duration) || 600
  const startedAt = Date.now()
  const delta = finalValue - startValue
  let lastValue = startValue
  page._countUpTimers[key] = setInterval(() => {
    const progress = Math.min((Date.now() - startedAt) / total, 1)
    const value =
      Math.round(
        (startValue + delta * easeOutCubic(progress)) * factor
      ) / factor
    if (value !== lastValue) {
      lastValue = value
      page.setData({ [key]: value })
    }
    if (progress >= 1) {
      stop(page, key)
      if (lastValue !== finalValue) page.setData({ [key]: finalValue })
    }
  }, 32)
}

module.exports = {
  run,
  stop,
  stopAll
}
