"""User-facing failure reasons for saved runs and for core errors without a host detail."""

LEGACY_GENERIC = '模型执行未能完成，已收到的内容保留。'
LEGACY_UNSUBMITTED = '作品尚未通过本轮提交步骤，请重新生成。'
UNSUBMITTED = '模型把作品代码写进了回答，但没有提交候选版本供检查。代码已保留，原作品未改动。'

_REASONS = {
    'auth_error': '模型服务拒绝了身份验证，请核对该模型的密钥和使用权限。',
    'rate_limited': '模型服务限制了请求频率，请稍后重试。',
    'request_error': '模型服务拒绝了请求参数。',
    'endpoint_not_found': '模型接口路径不存在，请核对服务地址和接口格式。',
    'network_error': '与模型服务的连接失败或在接收回复时中断。',
    'timeout': '等待模型服务响应超过了本轮时限。',
    'output_truncated': '模型服务报告已达到输出长度上限，回答没有生成完整。',
    'context_limit': '请求内容超过模型的上下文容量。',
    'protocol_error': '模型服务返回的数据不符合本次接口格式，无法读取完整回复或工具调用。',
    'invalid_response': '模型服务没有明确确认回复正常结束。',
    'upstream_error': '模型服务报告请求失败，记录中没有更具体的原因。',
    'content_filtered': '模型服务拒绝生成这次内容。',
    'resource_limit': '本机可用内存不足，无法处理本轮内容。',
    'tool_limit': '本轮已达到工具或模型步骤预算。',
    'artifact_check_missing': '候选已修改，尚未通过检查，原作品已保留。',
    'artifact_commit_missing': '候选已通过检查，尚未选定提交，原作品已保留。',
    'harness_host_failed': '本机处理模型请求或工具结果时发生内部错误。',
    'harness_interrupted': '本机生成进程的连接中断。',
}


def failure_reason(code, message=None):
    if code == 'artifact_unverified' and message == LEGACY_UNSUBMITTED:
        return UNSUBMITTED
    if message and message != LEGACY_GENERIC:
        return message
    if code and code.startswith('journal_'):
        return '本机未能保存或恢复本轮执行记录，已停止后续操作。'
    return _REASONS.get(code, '本机生成流程已停止，没有记录更具体的原因。')
