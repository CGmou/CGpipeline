@echo off
rem Start the MuffinPipeline hub without a console window (pythonw).
rem Output and errors go to Documents\muffinpipeline_system\hub.log.
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw main.py) || (start "" /min python main.py)
