"""Collision checks use the same canonical names as catalog question matching."""
from ..decomposition.evidence import device_name_key


class DeviceNameCollision(ValueError):
    """Invalid naming can be displayed for repair without loading devices."""


class DeviceNameRegistry:
    def __init__(self, devices=()):
        self.names = {}
        for device in devices:
            self.add(device)

    def conflict(self, value, device_id):
        if not isinstance(value, str) or not value:
            return ''
        for owner in self.names.get(device_name_key(value), []):
            if owner['device_id'] != device_id:
                return (f'设备名称或别名“{value}”与“{owner["display_name"]}”'
                        f'（{owner["device_id"]}）的名称或别名“{owner["matched_name"]}”规范化后重复；'
                        '请修改名称或别名以区分不同设备。')
        return ''

    def check(self, value, device_id):
        reason = self.conflict(value, device_id)
        if reason:
            raise DeviceNameCollision(reason)

    def add(self, device):
        identifier = device['device_id']
        for value in [identifier, device.get('display_name', ''), *device.get('aliases', [])]:
            if isinstance(value, str) and value:
                self.names.setdefault(device_name_key(value), []).append(dict(
                    device_id=identifier, display_name=device.get('display_name') or identifier, matched_name=value))
