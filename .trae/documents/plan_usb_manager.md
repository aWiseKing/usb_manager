# USB Manager 实施计划 (Plan)

## 1. 概述 (Summary)
用 Python 实现一个 Windows 系统的后台监控服务。程序默认拦截并禁用所有未经授权的 USB 设备，只有当设备插在特定的“授权 USB Hub”（通过 VID 和 PID 识别）上时，才会被允许并启用。该程序支持“允许级联普通 Hub”的拓扑结构（即不对普通 Hub 本身进行禁用，只禁用插在上面的非授权设备）。

## 2. 当前状态分析 (Current State Analysis)
- 当前目录为空，需从头搭建项目。
- Windows 操作系统不提供直接对物理 USB 端口“断电”的 API。标准的设备级管控方式是使用 SetupAPI 或 `pnputil` 命令在系统中禁用（Disable）设备实例。
- 识别一个设备是否插在“授权 USB Hub”上，需要获取 Windows 内部的“设备父子拓扑树（Device Topology）”。
- 程序运行必须具备 **管理员权限**。

## 3. 提议的更改 (Proposed Changes)

我们将创建以下文件：

### 3.1 `config.json` 或代码内置配置
- 用于存放“授权 USB Hub”的特征信息（如 `VID` 和 `PID`）。
- 提供一定的灵活性，允许未来添加其他白名单。

### 3.2 `usb_manager.py` (核心后台程序)
该程序包含以下核心模块：
1. **拓扑追踪模块 (Topology Tracker)**:
   - 借助 `ctypes` 调用 Windows 底层库 `cfgmgr32.dll`（使用 `CM_Locate_DevNodeW`, `CM_Get_Parent`, `CM_Get_Device_IDW` 等函数）。
   - 能够向上回溯任何 USB 设备的父节点链路，直到找到 Root Hub 为止。
2. **授权判定逻辑 (Auth Logic)**:
   - **允许规则 1 (授权链路)**：遍历某设备的所有祖先节点，若其中任意一个祖先的 `DeviceID` 匹配“授权 USB Hub”的 `VID&PID`，则该设备 **允许**。
   - **允许规则 2 (Hub 豁免)**：若设备本身是 USB Hub（`Service` 为 `usbhub`, `usbhub3` 等）或系统 Root Hub，则 **允许**。这是为了满足“允许级联普通 Hub”的需求。
   - **默认拒绝**：凡是不满足上述条件的 USB 设备或 USBSTOR 设备，均判定为 **拒绝**。
3. **设备控制模块 (Device Controller)**:
   - 使用 `subprocess` 执行 `pnputil /disable-device "<DeviceID>"` 来禁用被拒绝的设备。
   - 执行 `pnputil /enable-device "<DeviceID>"` 来启用被允许的设备（如果它之前被禁用了，现在插到了授权 Hub 上）。
4. **后台监控引擎 (Daemon Monitor)**:
   - 程序启动时，执行一次**全量扫描**，对所有现有设备进行合规性检查和状态重置。
   - 随后进入后台轮询模式（如每隔 2~3 秒使用 `wmi` 库查询一次 `Win32_PnPEntity`），监控新插入的设备并立即执行判定和管控。

### 3.3 `requirements.txt`
- 列出所需的 Python 依赖，包括 `wmi` 和 `pypiwin32`。

### 3.4 `run_admin.bat` (可选)
- 提供一个便捷的批处理脚本，自动请求管理员权限来启动 `usb_manager.py`。

## 4. 假设与决策 (Assumptions & Decisions)
- **决策 - 不禁用普通 Hub**：为了防止“授权 Hub 插在普通 Hub 上导致整条链路失效”，程序只针对具体的终端设备（如 U 盘、鼠标键盘等终端功能设备）进行禁用，对所有 Hub 类别设备放行。
- **决策 - 轮询替代事件订阅**：虽然 WMI 事件（`__InstanceCreationEvent`）能实时捕获设备插入，但在某些设备状态快速切换时容易漏判，基于短间隔（3秒）的全量 USB 设备轮询更加健壮，且开销极小。
- **假设**：用户能够提供准确的“授权 Hub”的 VID 和 PID（例如 `VID_1234&PID_5678`）。

## 5. 验证步骤 (Verification Steps)
1. 配置好授权 Hub 的 `VID` 和 `PID`。
2. 以管理员身份运行 `usb_manager.py`。
3. 将一个测试 U 盘插入电脑主板（或普通 Hub），预期：U 盘无法使用（在设备管理器中显示被禁用）。
4. 将该 U 盘拔下，插到“授权 USB Hub”上，预期：U 盘恢复正常，可以读写。
5. 拔下“授权 USB Hub”，再次将 U 盘插回主板，预期：U 盘再次被自动禁用。