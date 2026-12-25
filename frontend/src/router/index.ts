import { createRouter, createWebHistory } from 'vue-router'
import AccountForm from '../views/AccountForm.vue'
import TaskList from '../views/TaskList.vue'
import { useAuth } from '../stores/auth'
import { api, auth } from '../api/auth'
import axios from 'axios'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/tasks' },
    { path: '/login', name: 'login', component: AccountForm, meta: { guest: true } },
    { path: '/register', name: 'register', component: AccountForm, meta: { guest: true } },
    { path: '/change-password', name: 'password', component: AccountForm },
    { path: '/tasks', name: 'tasks', component: TaskList },
    { path: '/:pathMatch(.*)*', redirect: '/tasks' },
  ],
})

export function destination(path: unknown) {
  return path === '/change-password' ? path : '/tasks'
}

export function expire() {
  const store = useAuth()
  if (!store.user) return
  store.clear()
  store.notice = '登录已过期，请重新登录'
  void router.replace({ name: 'login', query: { next: router.currentRoute.value.path } })
}

let initialized = false
router.beforeEach(async to => {
  const store = useAuth()
  if (!initialized) {
    initialized = true
    try {
      const response = await auth.restore()
      store.start(response.data.data, expire)
    } catch (error) {
      if (!axios.isAxiosError(error) || error.response?.status !== 401)
        store.notice = '未能恢复会话，请重新登录'
    }
  }
  if (!store.user && !to.meta.guest) return { name: 'login', query: { next: to.path } }
  if (store.user && to.meta.guest) return '/tasks'
})

api.interceptors.request.use(config => {
  const token = useAuth().token
  if (token) config.headers.Authorization = 'Bearer ' + token
  return config
})
api.interceptors.response.use(response => response, error => {
  if (error.response?.status === 401 && useAuth().token &&
      error.config.headers.Authorization === 'Bearer ' + useAuth().token) expire()
  return Promise.reject(error)
})
