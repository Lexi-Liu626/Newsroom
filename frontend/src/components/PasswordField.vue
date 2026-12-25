<script setup lang="ts">
import { ref } from 'vue'
defineProps<{ label: string, current?: boolean }>()
const value = defineModel<string>({ required: true })
const visible = ref(false)
</script>

<template>
  <label>{{ label }}
    <span class="secret">
      <input v-model="value" :type="visible ? 'text' : 'password'" required
        :placeholder="current ? '请输入密码' : '8 至 128 个字符'"
        :autocomplete="current ? 'current-password' : 'new-password'"
        :minlength="current ? 1 : 8" maxlength="128">
      <button type="button" :aria-label="(visible ? '隐藏' : '显示') + label"
        :aria-pressed="visible" @click="visible = !visible">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true">
          <path d="M2 12Q12 -3 22 12Q12 27 2 12Z"/><circle cx="12" cy="12" r="3"/>
          <path v-if="visible" d="M3 3L21 21"/>
        </svg>
      </button>
    </span>
  </label>
</template>
