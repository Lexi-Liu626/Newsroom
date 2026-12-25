import axios from 'axios'

export interface User {
  id: number
  username: string
  display_name: string
  role: 'user' | 'admin'
}
export interface Session {
  user: User
  access_token: string
  expires_in: number
}
export interface Result<T> {
  code: number
  message: string
  data: T
  request_id: string
}

const config = { baseURL: '/api/news', timeout: 15000 }
const guest = axios.create(config)
export const api = axios.create(config)

export const auth = {
  register: (username: string, display_name: string, password: string) =>
    guest.post<Result<User>>('/auth/register', { username, display_name, password }),
  login: (username: string, password: string) =>
    guest.post<Result<Session>>('/auth/login', { username, password }),
  restore: () => guest.post<Result<Session>>('/auth/restore', null, {
    headers: { 'X-Newsroom-Request': 'restore' },
  }),
  logout: () => api.post('/auth/logout'),
  changePassword: (old_password: string, new_password: string) =>
    api.post('/auth/change-password', { old_password, new_password }),
}

export function errorMessage(error: unknown) {
  if (axios.isAxiosError(error) && error.response) {
    return error.response.data?.message || '请求失败，请稍后重试'
  }
  return '暂时无法连接编辑部，请检查网络后重试'
}
