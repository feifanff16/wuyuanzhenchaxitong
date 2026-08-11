<template>
  <section class="account-page">
    <div class="page-heading">
      <div>
        <h1>账户设置</h1>
        <p>修改当前登录账号的密码。修改成功后，新密码将在下次登录时生效。</p>
      </div>
    </div>

    <el-card class="account-card" shadow="never">
      <template #header>
        <div class="card-title">修改密码</div>
      </template>

      <el-alert
        title="密码至少 8 位，并且必须同时包含字母和数字。"
        type="info"
        :closable="false"
        show-icon
        class="password-tip"
      />

      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        @submit.prevent="submitPasswordChange"
      >
        <el-form-item label="当前密码" prop="oldPassword">
          <el-input
            v-model="form.oldPassword"
            data-test="old-password"
            type="password"
            autocomplete="current-password"
            show-password
            placeholder="请输入当前密码"
          />
        </el-form-item>

        <el-form-item label="新密码" prop="newPassword">
          <el-input
            v-model="form.newPassword"
            data-test="new-password"
            type="password"
            autocomplete="new-password"
            show-password
            placeholder="请输入新密码"
          />
        </el-form-item>

        <el-form-item label="确认新密码" prop="confirmPassword">
          <el-input
            v-model="form.confirmPassword"
            data-test="confirm-password"
            type="password"
            autocomplete="new-password"
            show-password
            placeholder="请再次输入新密码"
            @keyup.enter="submitPasswordChange"
          />
        </el-form-item>

        <el-form-item class="form-actions">
          <el-button
            data-test="change-password"
            type="primary"
            native-type="button"
            :loading="submitting"
            @click="submitPasswordChange"
          >
            保存新密码
          </el-button>
        </el-form-item>
      </el-form>
    </el-card>
  </section>
</template>

<script setup lang="ts">
import { reactive, ref } from 'vue'
import { ElMessage, type FormInstance, type FormRules } from 'element-plus'
import { authApi } from '@/api/auth'

const formRef = ref<FormInstance>()
const submitting = ref(false)
const form = reactive({
  oldPassword: '',
  newPassword: '',
  confirmPassword: '',
})

const validatePassword = (_rule: unknown, value: string, callback: (error?: Error) => void) => {
  if (!value) callback(new Error('请输入新密码'))
  else if (value.length < 8) callback(new Error('密码长度至少 8 位'))
  else if (!/[A-Za-z]/.test(value) || !/\d/.test(value)) callback(new Error('密码必须同时包含字母和数字'))
  else callback()
}

const validateConfirmation = (_rule: unknown, value: string, callback: (error?: Error) => void) => {
  if (!value) callback(new Error('请再次输入新密码'))
  else if (value !== form.newPassword) callback(new Error('两次输入的新密码不一致'))
  else callback()
}

const rules: FormRules = {
  oldPassword: [{ required: true, message: '请输入当前密码', trigger: 'blur' }],
  newPassword: [{ validator: validatePassword, trigger: ['blur', 'change'] }],
  confirmPassword: [{ validator: validateConfirmation, trigger: ['blur', 'change'] }],
}

function resetForm() {
  form.oldPassword = ''
  form.newPassword = ''
  form.confirmPassword = ''
  formRef.value?.clearValidate()
}

async function submitPasswordChange() {
  if (!formRef.value || submitting.value) return
  if (form.newPassword !== form.confirmPassword) {
    ElMessage.error('两次输入的新密码不一致')
    return
  }
  submitting.value = true
  try {
    await formRef.value.validate()
  } catch {
    submitting.value = false
    return
  }

  try {
    await authApi.changePassword({
      old_password: form.oldPassword,
      new_password: form.newPassword,
    })
    ElMessage.success('密码修改成功')
    resetForm()
  } catch (error: any) {
    const detail = error?.response?.data?.detail
    ElMessage.error(typeof detail === 'string' ? detail : '密码修改失败，请稍后重试')
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.account-page { width:100%;max-width:760px;margin:0 auto; }
.page-heading { margin-bottom:18px; }
.page-heading h1 { margin:0;color:#0F172A;font-size:24px;line-height:1.35; }
.page-heading p { margin:6px 0 0;color:#64748B;font-size:14px;line-height:1.6; }
.account-card { border:1px solid #E2E8F0; }
.card-title { color:#0F172A;font-size:16px;font-weight:600; }
.password-tip { margin-bottom:20px; }
.account-card :deep(.el-form) { max-width:520px; }
.form-actions { margin-top:8px;margin-bottom:0; }
@media (max-width: 720px) {
  .account-page { max-width:none; }
  .page-heading h1 { font-size:20px; }
}
</style>
