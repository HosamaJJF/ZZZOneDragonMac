"""PyInstaller 依赖清单与冻结运行时基准模块清单（不打入 upstream 业务源码）。

upstream/src/ 在运行时从用户数据目录动态加载，PyInstaller 无法在编译期静态扫描其 import；
此处集中列出上游代码在 macOS 运行所需的全部第三方与标准库依赖，同时在打包时作为
`_MEIPASS/module_manifest.py` 随 `.app` 分发，供上游 `runtime_compatibility` 在热更新前
检查新增导入是否可由当前 macOS 启动器运行时满足。
"""

import sys

if not getattr(sys, "frozen", False):
    # 标准库（供动态加载的上游模块与适配层使用）
    import abc  # noqa: F401
    import argparse  # noqa: F401
    import ast  # noqa: F401
    import atexit  # noqa: F401
    import base64  # noqa: F401
    import builtins  # noqa: F401
    import collections  # noqa: F401
    import collections.abc  # noqa: F401
    import concurrent.futures  # noqa: F401
    import contextlib  # noqa: F401
    import contextvars  # noqa: F401
    import copy  # noqa: F401
    import csv  # noqa: F401
    import ctypes  # noqa: F401
    import dataclasses  # noqa: F401
    import datetime  # noqa: F401
    import difflib  # noqa: F401
    import email.header  # noqa: F401
    import email.mime.image  # noqa: F401
    import email.mime.multipart  # noqa: F401
    import email.mime.text  # noqa: F401
    import email.utils  # noqa: F401
    import enum  # noqa: F401
    import fcntl  # noqa: F401
    import functools  # noqa: F401
    import gc  # noqa: F401
    import gettext  # noqa: F401
    import glob  # noqa: F401
    import hashlib  # noqa: F401
    import hmac  # noqa: F401
    import html  # noqa: F401
    import http.client  # noqa: F401
    import http.server  # noqa: F401
    import importlib  # noqa: F401
    import importlib.metadata  # noqa: F401
    import importlib.util  # noqa: F401
    import inspect  # noqa: F401
    import io  # noqa: F401
    import json  # noqa: F401
    import locale  # noqa: F401
    import logging  # noqa: F401
    import logging.handlers  # noqa: F401
    import math  # noqa: F401
    import os  # noqa: F401
    import os.path  # noqa: F401
    import pathlib  # noqa: F401
    import platform  # noqa: F401
    import plistlib  # noqa: F401
    import queue  # noqa: F401
    import random  # noqa: F401
    import re  # noqa: F401
    import secrets  # noqa: F401
    import shutil  # noqa: F401
    import signal  # noqa: F401
    import smtplib  # noqa: F401
    import socket  # noqa: F401
    import sqlite3  # noqa: F401
    import stat  # noqa: F401
    import string  # noqa: F401
    import struct  # noqa: F401
    import subprocess  # noqa: F401
    import tempfile  # noqa: F401
    import threading  # noqa: F401
    import time  # noqa: F401
    import tomllib  # noqa: F401
    import traceback  # noqa: F401
    import types  # noqa: F401
    import typing  # noqa: F401
    import urllib.error  # noqa: F401
    import urllib.parse  # noqa: F401
    import urllib.request  # noqa: F401
    import uuid  # noqa: F401
    import warnings  # noqa: F401
    import webbrowser  # noqa: F401
    import xml.etree.ElementTree  # noqa: F401
    import zipfile  # noqa: F401

    # 第三方核心依赖（视觉 / OCR / 加密签名 / 音频重采样 / Git / 推送 / 网络 / 几何）
    import _cffi_backend  # noqa: F401

    # macOS 原生桥接（pynput / pyautogui / qframelesswindow 使用）
    import AppKit  # noqa: F401
    import certifi  # noqa: F401
    import cffi  # noqa: F401
    import charset_normalizer  # noqa: F401
    import Cocoa  # noqa: F401
    import CoreFoundation  # noqa: F401
    import cryptography  # noqa: F401
    import cryptography.hazmat.primitives.asymmetric.padding  # noqa: F401
    import cryptography.hazmat.primitives.serialization  # noqa: F401
    import cv2  # noqa: F401
    import cv2.typing  # noqa: F401
    import darkdetect  # noqa: F401
    import Foundation  # noqa: F401
    import gensim  # noqa: F401
    import idna  # noqa: F401
    import numpy  # noqa: F401
    import objc  # noqa: F401
    import onnxruntime  # noqa: F401
    import packaging.requirements  # noqa: F401
    import packaging.specifiers  # noqa: F401
    import packaging.version  # noqa: F401
    import PIL.Image  # noqa: F401
    import PIL.ImageDraw  # noqa: F401
    import PIL.ImageFont  # noqa: F401
    import psutil  # noqa: F401
    import pyautogui  # noqa: F401
    import pyclipper  # noqa: F401
    import pygetwindow  # noqa: F401
    import pygit2  # noqa: F401
    import pygit2.enums  # noqa: F401
    import pynput.keyboard  # noqa: F401
    import pynput.mouse  # noqa: F401

    # Qt / Fluent Widgets / Frameless Window
    import PySide6.QtCore  # noqa: F401
    import PySide6.QtGui  # noqa: F401
    import PySide6.QtMultimedia  # noqa: F401
    import PySide6.QtMultimediaWidgets  # noqa: F401
    import PySide6.QtNetwork  # noqa: F401
    import PySide6.QtQml  # noqa: F401
    import PySide6.QtQuick  # noqa: F401
    import PySide6.QtSvg  # noqa: F401
    import PySide6.QtWidgets  # noqa: F401
    import qfluentwidgets  # noqa: F401
    import qfluentwidgets.common.animation  # noqa: F401
    import qfluentwidgets.common.overload  # noqa: F401
    import qfluentwidgets.common.smooth_scroll  # noqa: F401
    import qfluentwidgets.components.navigation.pivot  # noqa: F401
    import qfluentwidgets.components.settings.expand_setting_card  # noqa: F401
    import qfluentwidgets.components.settings.setting_card  # noqa: F401
    import qfluentwidgets.components.widgets.frameless_window  # noqa: F401
    import qfluentwidgets.components.widgets.teaching_tip  # noqa: F401
    import qfluentwidgets.window.stacked_widget  # noqa: F401
    import qframelesswindow  # noqa: F401
    import qframelesswindow.mac  # noqa: F401
    import Quartz  # noqa: F401
    import requests  # noqa: F401
    import rubicon.objc  # noqa: F401
    import scipy.fft  # noqa: F401
    import scipy.io.wavfile  # noqa: F401
    import scipy.signal  # noqa: F401
    import scipy.spatial  # noqa: F401
    import shapely.geometry  # noqa: F401
    import shiboken6  # noqa: F401
    import urllib3  # noqa: F401
    import websocket  # noqa: F401
    import yaml  # noqa: F401
