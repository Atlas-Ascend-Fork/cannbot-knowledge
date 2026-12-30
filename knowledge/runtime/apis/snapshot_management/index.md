# 快照管理

进程状态锁定、备份、恢复、解锁及快照回调注册接口（试验特性）。

- [aclrt_snap_shot_process_lock.md](aclrt_snap_shot_process_lock.md)：锁定目标进程，阻塞部分 Runtime 接口调用，为本进程或跨进程快照备份做准备。试验特性。
- [aclrt_snap_shot_process_backup.md](aclrt_snap_shot_process_backup.md)：将目标进程的 Device 资源备份到 Host 侧，支持本进程和跨进程快照。目标进程须已锁定且有活动的 Context。试验特性。
- [aclrt_snap_shot_process_restore.md](aclrt_snap_shot_process_restore.md)：从最后一次备份点恢复目标进程的 Device 资源，支持本进程和跨进程快照恢复。试验特性。
- [aclrt_snap_shot_process_unlock.md](aclrt_snap_shot_process_unlock.md)：解除目标进程的快照锁，唤醒被阻塞的 Runtime 接口调用。支持跨进程解锁。试验特性。
- [aclrt_snap_shot_callback_register.md](aclrt_snap_shot_callback_register.md)：注册快照回调
- [aclrt_snap_shot_callback_unregister.md](aclrt_snap_shot_callback_unregister.md)：取消注册快照回调
