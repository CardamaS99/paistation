#!/usr/bin/env python3
"""The graphics cards Vulkan offers, as JSON: [{"id": "10de:1f11", "name": "NVIDIA GeForce RTX 2060", "dedicated": true}].

server.py runs it on its own process, so that a driver that crashes takes nothing else down and the
dedicated card of a laptop is not kept awake. Standard library only; without Vulkan the list is empty.

Usage: python3 setup/gpu.py
"""
import ctypes as C
import json
import struct

DEDICATED = 2  # VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU


class InstanceInfo(C.Structure):
    _fields_ = [('type', C.c_int), ('next', C.c_void_p), ('flags', C.c_uint32), ('app', C.c_void_p),
                ('layer_count', C.c_uint32), ('layers', C.c_void_p), ('extension_count', C.c_uint32),
                ('extensions', C.c_void_p)]


def cards():
    try:
        vk = C.CDLL('libvulkan.so.1')
    except OSError:
        return []
    instance, count = C.c_void_p(), C.c_uint32()
    if vk.vkCreateInstance(C.byref(InstanceInfo(type=1)), None, C.byref(instance)):
        return []
    vk.vkEnumeratePhysicalDevices(instance, C.byref(count), None)
    devices = (C.c_void_p * count.value)()
    vk.vkEnumeratePhysicalDevices(instance, C.byref(count), devices)
    found = []
    for device in devices[:count.value]:
        # VkPhysicalDeviceProperties: API and driver versions, vendor, device, type, name[256], then the limits
        buffer = C.create_string_buffer(4096)
        vk.vkGetPhysicalDeviceProperties(C.c_void_p(device), buffer)
        _, _, vendor, model, kind = struct.unpack('=5I', buffer.raw[:20])
        card = {'id': '%04x:%04x' % (vendor, model), 'name': buffer.raw[20:276].split(b'\0')[0].decode('utf-8', 'replace'),
                'dedicated': kind == DEDICATED}
        if card not in found:  # a driver installed twice lists its card twice
            found.append(card)
    vk.vkDestroyInstance(instance, None)
    return found


if __name__ == '__main__':
    print(json.dumps(cards()))
