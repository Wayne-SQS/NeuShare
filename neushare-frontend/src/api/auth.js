import request from './request'

export function login(username, password) {
  return request({
    url: '/auth/login',
    method: 'post',
    data: { username, password }
  })
}

export function register(data) {
  return request({
    url: '/auth/register',
    method: 'post',
    data
  })
}

export function getUserInfo() {
  return request({
    url: '/auth/info',
    method: 'get'
  })
}

// 服务端把当前 token 的 jti 拉黑（Redis），改密码/登出后旧 token 立即失效
export function logout() {
  return request({
    url: '/auth/logout',
    method: 'post'
  })
}

export function updateUserInfo(data) {
  return request({
    url: '/auth/info',
    method: 'put',
    data
  })
}

export function updatePassword(oldPassword, newPassword) {
  return request({
    url: '/auth/password',
    method: 'put',
    params: { oldPassword, newPassword }
  })
}
