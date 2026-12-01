"""Display metadata derived from actual engine messages, without estimated totals."""
import re


def progress_detail(status, message=''):
    if status == 'queued':
        phase, label, stage = 'queued', '等待计算', -1
    elif status == 'finished':
        phase, label, stage = 'finished', '处理完成', 4
    elif status in {'failed', 'cancelled', 'interrupted'}:
        phase, label, stage = status, {'failed':'处理失败','cancelled':'已取消','interrupted':'运行已中断'}[status], -1
    elif any(word in message for word in ('写入', '输出', '清单', '校验')):
        phase, label, stage = 'write', '写入与校验', 3
    elif any(word in message for word in ('配准', '位移', '匹配', '位姿', '特征')):
        phase, label, stage = 'align', '对齐与几何', 1
    elif any(word in message for word in ('解码', '读取素材')):
        phase, label, stage = 'decode', '解码与读取', 1
    elif any(word in message for word in ('准备', '开始', '检查')):
        phase, label, stage = 'prepare', '准备素材', 0
    else:
        phase, label, stage = 'process', '计算影像', 2
    detail = {'phase':phase,'label':label,'stage_index':stage,'message':message}
    match = re.search(r'(?<!\d)(\d+)\s*/\s*(\d+)(?!\d)', message)
    if match:
        current, total = map(int, match.groups())
        if 0 <= current <= total and total > 0:
            detail.update(current=current, total=total, scope='stage')
    return detail


def job_event(job):
    return {key:job.get(key) for key in ('id','revision','status','progress','progress_detail','started_at','finished_at')}
