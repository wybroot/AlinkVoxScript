import axios from 'axios'
const messages: Record<string, string> = {
  CONFIG_CONFLICT: '配置冲突，请检查名称或默认状态。',
  FOLDER_NOT_EMPTY:
    '文件夹非空，请先移走子文件夹和转写，检查实时会话归档位置。',
  TAG_DUPLICATE: '已有同名标签。',
  VERSION_CONFLICT: '其他人已保存了新版本，本地修改已保留。',
  VERSION_LOCKED: '当前版本已锁定，暂时不能保存。',
  FORBIDDEN: '你没有执行此操作的权限。',
  LIVE_CONCURRENCY_LIMIT: '已有实时会话进行中，请等当前会话结束后再试。',
  LIVE_BACKEND_UNAVAILABLE: '实时服务暂不可用，请稍后重试。',
  SESSION_STATE_INVALID: '会话状态已变化，请刷新页面。',
  AUTH_INVALID_CREDENTIALS: '账号、密码或原密码不正确。',
  AUTH_TOKEN_INVALID: '登录已过期，请重新登录。',
  AUTH_TOKEN_REVOKED: '登录已失效，请重新登录。',
  ACCOUNT_DISABLED: '账号已被停用，请联系管理员。',
  MUST_CHANGE_PASSWORD: '请先修改初始密码。',
  RATE_LIMITED: '尝试过于频繁，请稍后重试。',
  ENGINE_UNAVAILABLE: '识别引擎暂不可用，请联系管理员。',
  FILE_FORMAT_UNSUPPORTED: '无法读取此文件的音频，请检查文件格式。',
  FILE_TOO_LARGE: '文件大小或时长超出系统限制。',
  STORAGE_QUOTA_EXCEEDED: '存储空间不足，请联系管理员。',
  STORAGE_BACKEND_UNAVAILABLE: '文件存储暂不可用，请稍后重试。',
  UPLOAD_INCOMPLETE: '上传未完成或校验失败，请重新上传。',
  FILE_REFERENCE_UNAVAILABLE: '上传引用不可用，请重新上传。',
  FILE_EXPIRED: '音频未生成、未保存或已过期。',
  MEDIA_DECODE_FAILED: '音频解码失败，请更换文件。',
  NOT_FOUND: '记录不存在或你没有访问权限。',
  VALIDATION_ERROR: '请检查填写内容是否符合要求。',
}
export function staleTranscript(error: unknown) {
  return (
    axios.isAxiosError(error) &&
    [403, 404, 409, 423].includes(error.response?.status ?? 0)
  )
}
export function errorMessage(error: unknown): string {
  if (
    axios.isAxiosError<{ detail?: { feature?: string } }>(error) &&
    error.response?.data.detail?.feature === 'diarization'
  )
    return '尚未配置说话人分离模型，请取消“区分说话人”后重试。'
  if (axios.isAxiosError<{ code?: string }>(error))
    return (
      messages[error.response?.data.code || ''] ||
      '请求未完成，请检查网络或稍后重试。'
    )
  return '操作未完成，请稍后重试。'
}
export function jobError(code: string | null): string {
  return messages[code || ''] || '转写未成功，请重新上传或联系管理员。'
}
