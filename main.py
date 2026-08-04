"""
小车机器人 WiFi 批量配网工具 — 程序入口 (Flet)
"""
import flet as ft
from gui_flet import CarConnectApp


def main(page: ft.Page):
    CarConnectApp(page)


if __name__ == "__main__":
    ft.run(main)
