import { ref } from 'vue'
import { defineStore } from 'pinia'
import type { Session, User } from '../api/auth'

export const useAuth = defineStore('auth', () => {
  const user = ref<User | null>(null)
  const token = ref('')
  const notice = ref('')
  let timer: number | undefined

  function clear() {
    window.clearTimeout(timer)
    token.value = ''
    user.value = null
  }

  function start(session: Session, expire: () => void) {
    clear()
    user.value = session.user
    token.value = session.access_token
    timer = window.setTimeout(expire, session.expires_in * 1000)
  }

  return { user, token, notice, clear, start }
})
