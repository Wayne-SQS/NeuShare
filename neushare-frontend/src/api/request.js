import axios from 'axios'
import { ElMessage } from 'element-plus'
import router from '@/router'

const request = axios.create({
  baseURL: '/api',
  timeout: 10000
})

// 同一时间多请求失败会叠一屏一模一样的红色提示，看起来像页面出错。
// 相同文案在 1.6s 内只弹一次，保留首个提示即可。
const recentMessages = new Map()
const notifyError = (message) => {
  const text = message || '请求失败'
  const now = Date.now()
  if (now - (recentMessages.get(text) || 0) < 1600) return
  recentMessages.set(text, now)
  ElMessage.error(text)
}

request.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('token')
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  },
  (error) => {
    return Promise.reject(error)
  }
)

request.interceptors.response.use(
  (response) => {
    // 二进制响应（下载）直接返回完整 response，便于读取 headers 与 blob 数据。
    // 后端业务异常统一返回 HTTP 200 + JSON body，下载失败时会拿到一个 JSON 内容的 blob，
    // 由调用方按 content-type 自行区分，不在此处弹错。
    if (response.config.responseType === 'blob' || response.config.responseType === 'arraybuffer') {
      return response
    }
    const res = response.data
    if (res.code === 200 || res.code === 0) {
      return res
    } else {
      notifyError(res.message || '请求失败')
      return Promise.reject(new Error(res.message || '请求失败'))
    }
  },
  (error) => {
    if (error.response) {
      switch (error.response.status) {
        case 401:
          notifyError('登录已过期，请重新登录')
          localStorage.removeItem('token')
          localStorage.removeItem('user')
          router.push('/login')
          break
        case 403:
          notifyError('没有权限访问')
          break
        case 404:
          notifyError('请求资源不存在')
          break
        case 500:
          notifyError('服务器错误')
          break
        default:
          notifyError(error.response.data?.message || '请求失败')
      }
    } else {
      notifyError('网络连接失败')
    }
    return Promise.reject(error)
  }
)

export default request
