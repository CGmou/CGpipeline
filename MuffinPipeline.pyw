"""Double-click to start the MuffinPipeline hub with no console window.

Windows opens .pyw files with pythonw, so nothing but the hub appears. (Output and errors go
to Documents\\muffinpipeline_system\\hub.log.) You can also pin a shortcut to this file to the
taskbar or Start menu.
"""
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE)
sys.path.insert(0, HERE)
runpy.run_path(os.path.join(HERE, "main.py"), run_name="__main__")
