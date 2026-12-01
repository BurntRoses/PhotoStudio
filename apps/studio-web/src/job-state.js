export const STATUS = {
  queued: '排队中', running: '处理中', finished: '已完成',
  failed: '失败', cancelled: '已取消', interrupted: '已中断',
};
export const ACTIVE = new Set(['queued', 'running']);
