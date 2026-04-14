import time
import json
import ctypes
from ctypes import wintypes
import subprocess
import wmi
import logging
import sys
import os

# 配置日志
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

# 加载 cfgmgr32.dll 用于拓扑查询
try:
    cfgmgr32 = ctypes.WinDLL("cfgmgr32.dll")
    CM_Locate_DevNodeW = cfgmgr32.CM_Locate_DevNodeW
    CM_Get_Parent = cfgmgr32.CM_Get_Parent
    CM_Get_Device_IDW = cfgmgr32.CM_Get_Device_IDW
except Exception as e:
    logging.error(f"无法加载 cfgmgr32.dll: {e}")
    sys.exit(1)

def get_parent_device_id(device_id):
    """获取给定设备的父设备 DeviceID"""
    dev_inst = wintypes.DWORD()
    ret = CM_Locate_DevNodeW(ctypes.byref(dev_inst), device_id, 0)
    if ret != 0:
        return None
    
    parent_inst = wintypes.DWORD()
    ret = CM_Get_Parent(ctypes.byref(parent_inst), dev_inst.value, 0)
    if ret != 0:
        return None
    
    buffer = ctypes.create_unicode_buffer(256)
    ret = CM_Get_Device_IDW(parent_inst.value, buffer, ctypes.sizeof(buffer) // 2, 0)
    if ret != 0:
        return None
    
    return buffer.value

def is_admin():
    """检查是否拥有管理员权限"""
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except:
        return False

def control_device(device_id, enable=True):
    """启用或禁用设备"""
    action = "/enable-device" if enable else "/disable-device"
    cmd = ["pnputil", action, device_id]
    try:
        # 使用 CREATE_NO_WINDOW 避免弹出黑框
        creationflags = 0x08000000
        result = subprocess.run(cmd, capture_output=True, text=True, creationflags=creationflags)
        if result.returncode == 0:
            status = "启用" if enable else "禁用"
            logging.info(f"成功{status}设备: {device_id}")
        else:
            status = "启用" if enable else "禁用"
            logging.error(f"{status}设备失败: {device_id}, 错误: {result.stderr.strip()}")
    except Exception as e:
        logging.error(f"执行 pnputil 命令出错: {e}")

def load_config():
    """加载配置文件"""
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    if not os.path.exists(config_path):
        logging.error(f"未找到配置文件: {config_path}")
        sys.exit(1)
    
    with open(config_path, "r", encoding="utf-8") as f:
        try:
            config = json.load(f)
            hubs = config.get("authorized_hubs", [])
            if not hubs:
                logging.error("配置文件中缺少 authorized_hubs 列表")
                sys.exit(1)
            
            identifiers = []
            for hub in hubs:
                vid = hub.get("vid", "").strip().upper()
                pid = hub.get("pid", "").strip().upper()
                if vid and pid:
                    identifiers.append(f"VID_{vid}&PID_{pid}")
            
            if not identifiers:
                logging.error("配置文件中没有有效的 vid 和 pid")
                sys.exit(1)
                
            return identifiers
        except json.JSONDecodeError:
            logging.error("配置文件 JSON 格式错误")
            sys.exit(1)

def is_device_allowed(device_id, service, auth_identifiers):
    """
    判断设备是否被允许：
    1. 自身是 Root Hub 或级联 Hub。
    2. 父节点链路中包含 Authorized Hub 之一。
    """
    device_id_upper = device_id.upper()
    
    # 规则 1：系统基础 Hub，不可禁用，否则整个 USB 树会挂掉
    if device_id_upper.startswith("USB\\ROOT_HUB") or device_id_upper.startswith("PCI\\"):
        return True
    
    # 规则 2：级联的普通 USB Hub
    # 检查服务名是否为 usbhub, usbhub3, usbhub31 等
    if service and service.lower().startswith("usbhub"):
        return True
    
    # 规则 3：追溯拓扑链路，查看是否挂在 Authorized Hub 之下
    current_id = device_id
    while current_id:
        current_id_upper = current_id.upper()
        for auth_id in auth_identifiers:
            if auth_id in current_id_upper:
                return True
        parent_id = get_parent_device_id(current_id)
        if not parent_id or parent_id == current_id:
            break
        current_id = parent_id
        
    return False

def scan_and_enforce(c, auth_identifiers):
    """扫描所有 USB 设备并执行管控"""
    try:
        # 查询所有 USB 和 USBSTOR 相关的设备
        # ConfigManagerErrorCode = 22 表示设备已被禁用
        query = "SELECT DeviceID, Service, ConfigManagerErrorCode, Name FROM Win32_PnPEntity WHERE DeviceID LIKE 'USB%' OR DeviceID LIKE 'USBSTOR%'"
        devices = c.query(query)
        
        for d in devices:
            device_id = d.DeviceID
            if not device_id:
                continue
                
            service = d.Service
            is_disabled = (d.ConfigManagerErrorCode == 22)
            
            allowed = is_device_allowed(device_id, service, auth_identifiers)
            
            if allowed and is_disabled:
                logging.info(f"发现被禁用的受权设备，准备启用: {d.Name} ({device_id})")
                control_device(device_id, enable=True)
            elif not allowed and not is_disabled:
                logging.warning(f"发现未经授权的活动设备，准备禁用: {d.Name} ({device_id})")
                control_device(device_id, enable=False)
                
    except Exception as e:
        logging.error(f"扫描设备时出错: {e}")

def restore_all_devices(c):
    """扫描所有被禁用的 USB 设备并将其启用"""
    try:
        logging.info("开始恢复所有 USB 设备...")
        query = "SELECT DeviceID, ConfigManagerErrorCode, Name FROM Win32_PnPEntity WHERE DeviceID LIKE 'USB%' OR DeviceID LIKE 'USBSTOR%'"
        devices = c.query(query)
        
        count = 0
        for d in devices:
            device_id = d.DeviceID
            if not device_id:
                continue
                
            is_disabled = (d.ConfigManagerErrorCode == 22)
            
            if is_disabled:
                logging.info(f"发现被禁用的设备，准备启用: {d.Name} ({device_id})")
                control_device(device_id, enable=True)
                count += 1
                
        logging.info(f"恢复完成，共启用了 {count} 个设备。")
    except Exception as e:
        logging.error(f"恢复设备时出错: {e}")

def manage_usb_devices():
    """扫描所有 USB 设备并管控"""
    import argparse
    parser = argparse.ArgumentParser(description="USB Manager - 控制和监控 USB 设备状态")
    parser.add_argument("--restore", action="store_true", help="运行一次性任务：恢复启用所有被禁用的 USB 设备")
    args = parser.parse_args()

    if not is_admin():
        logging.error("请以管理员权限运行此程序！")
        # 可以取消注释下面两行以自动请求提权
        # ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, " ".join(sys.argv), None, 1)
        sys.exit(1)
        
    c = wmi.WMI()

    if args.restore:
        restore_all_devices(c)
        return

    auth_identifiers = load_config()
    logging.info(f"USB Manager 已启动。授权 Hub 标识符: {', '.join(auth_identifiers)}")
    logging.info("开始后台监控 USB 设备...")
    
    while True:
        scan_and_enforce(c, auth_identifiers)
        time.sleep(3)  # 每 3 秒轮询一次

if __name__ == "__main__":
    manage_usb_devices()
