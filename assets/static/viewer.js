import { btn, el, input, label, row, stack } from './kit.js'

// Only the self-contained, non-indexed triangle format exported by the studio is accepted.
function mesh(buffer) {
  const view = new DataView(buffer)
  const read = (at) => view.getUint32(at, true)
  if (
    read(0) !== 0x46546c67 ||
    read(4) !== 2 ||
    read(8) !== buffer.byteLength ||
    read(12) > 1024 * 1024 ||
    read(16) !== 0x4e4f534a
  )
    throw new Error('无效的 GLB 文件')
  const doc = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 20, read(12))))
  const bin = 28 + read(12)
  if (read(bin - 4) !== 0x004e4942 || doc.asset.generator !== 'WorkLoom Assets') {
    throw new Error('仅支持本工作台导出的 GLB')
  }
  const attributes = doc.meshes[0].primitives[0].attributes
  const count = doc.accessors[attributes.POSITION].count
  if (!Number.isSafeInteger(count) || count <= 0 || count > 300000 || count % 3) {
    throw new Error('模型尺寸超出预览范围')
  }
  const [vertices, normals, colors] = ['POSITION', 'NORMAL', 'COLOR_0'].map((key) => {
    const descriptor = doc.accessors[attributes[key]]
    const chunk = doc.bufferViews[descriptor.bufferView]
    if (
      descriptor.count !== count ||
      descriptor.componentType !== 5126 ||
      descriptor.type !== 'VEC3' ||
      !Number.isSafeInteger(chunk.byteOffset) ||
      chunk.byteOffset < 0 ||
      chunk.byteLength !== count * 12
    ) {
      throw new Error('不支持的顶点属性')
    }
    const f = new Float32Array(buffer, bin + chunk.byteOffset, count * 3)
    if (!f.every(Number.isFinite)) throw new Error('无效的顶点数据')
    return f
  })
  const low = [Infinity, Infinity, Infinity],
    high = low.map((v) => -v)
  vertices.forEach((value, i) => {
    low[i % 3] = Math.min(value, low[i % 3])
    high[i % 3] = Math.max(value, high[i % 3])
  })
  const center = low.map((value, i) => (value + high[i]) / 2)
  const span = Math.max(...low.map((value, i) => high[i] - value), 1e-8)
  for (let i = 0; i < vertices.length; i++) vertices[i] = (vertices[i] - center[i % 3]) / span
  return { vertices, normals, colors }
}

export function viewer(buffer) {
  const { vertices, normals, colors } = mesh(buffer)
  const size = 560
  const canvas = el('canvas.model', { width: size, height: size, 'aria-label': '拖动模型可旋转视角' })
  const context = canvas.getContext('2d')
  const xyz = new Float32Array(vertices.length)
  const depth = new Float32Array(size * size)
  const frame = context.createImageData(size, size)
  const pixel = frame.data
  const slider = (v, low, high) => input(v, '', { type: 'range', min: low, max: high })
  const yaw = slider(28, -180, 180),
    pitch = slider(18, -85, 85),
    zoom = slider(87, 30, 200)

  function draw() {
    const a = (yaw.valueAsNumber * Math.PI) / 180,
      b = (pitch.valueAsNumber * Math.PI) / 180
    const [c, s, u, v] = [Math.cos(a), Math.sin(a), Math.cos(b), Math.sin(b)]
    const scale = (zoom.valueAsNumber * size) / 100
    const project = (x, y, z) => [
      x * c - z * s,
      y * u - (x * s + z * c) * v,
      y * v + (x * s + z * c) * u,
    ]
    for (let i = 0; i < vertices.length; i += 3) {
      const [x, y, z] = project(vertices[i], vertices[i + 1], vertices[i + 2])
      xyz[i] = size / 2 + x * scale
      xyz[i + 1] = size / 2 - y * scale
      xyz[i + 2] = z
    }
    pixel.fill(0)
    depth.fill(-Infinity)
    for (let i = 0; i < xyz.length; i += 9) {
      const [nx, ny, nz] = project(normals[i], normals[i + 1], normals[i + 2])
      if (nz <= 0) continue
      const light = 0.46 + 0.71 * Math.max(0, -nx * 0.54 + ny * 0.7 + nz * 0.47)
      const shade = [0, 1, 2].map((k) => 255 * Math.pow(colors[i + k] * light, 1 / 2.2))
      const x0 = xyz[i],
        y0 = xyz[i + 1],
        z0 = xyz[i + 2]
      const x1 = xyz[i + 3],
        y1 = xyz[i + 4],
        z1 = xyz[i + 5]
      const x2 = xyz[i + 6],
        y2 = xyz[i + 7],
        z2 = xyz[i + 8]
      const det = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
      if (Math.abs(det) < 1e-6) continue
      const minX = Math.max(0, Math.ceil(Math.min(x0, x1, x2))),
        maxX = Math.min(size - 1, Math.max(x0, x1, x2))
      const minY = Math.max(0, Math.ceil(Math.min(y0, y1, y2))),
        maxY = Math.min(size - 1, Math.max(y0, y1, y2))
      for (let y = minY; y <= maxY; y++) {
        for (let x = minX; x <= maxX; x++) {
          const t = ((x - x0) * (y2 - y0) - (y - y0) * (x2 - x0)) / det
          const r = ((y - y0) * (x1 - x0) - (x - x0) * (y1 - y0)) / det
          if (t < 0 || r < 0 || t + r > 1) continue
          const z = z0 + (z1 - z0) * t + (z2 - z0) * r
          const k = y * size + x
          if (depth[k] >= z) continue
          depth[k] = z
          pixel[k * 4] = shade[0]
          pixel[k * 4 + 1] = shade[1]
          pixel[k * 4 + 2] = shade[2]
          pixel[k * 4 + 3] = 255
        }
      }
    }
    context.putImageData(frame, 0, 0)
  }
  let scheduled = false,
    origin
  function update() {
    if (!scheduled)
      requestAnimationFrame(() => {
        scheduled = false
        draw()
      })
    scheduled = true
  }
  for (const control of [yaw, pitch, zoom]) control.oninput = update
  canvas.onpointerdown = (e) => {
    canvas.setPointerCapture(e.pointerId)
    origin = [e.clientX, e.clientY, +yaw.value, +pitch.value]
  }
  canvas.onpointermove = (e) => {
    if (!origin) return
    yaw.value = origin[2] - (e.clientX - origin[0]) * 0.7
    pitch.value = origin[3] + (e.clientY - origin[1]) * 0.7
    update()
  }
  canvas.onpointerup = canvas.onpointercancel = () => {
    origin = null
  }
  draw()
  return stack(
    canvas,
    row(
      label('旋转', yaw),
      label('俯仰', pitch),
      label('缩放', zoom),
      btn('复位', () => {
        yaw.value = 28
        pitch.value = 18
        zoom.value = 87
        draw()
      }),
    ),
  )
}
