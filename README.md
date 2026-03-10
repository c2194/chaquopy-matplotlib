# Chaquopy Matplotlib demo

This is the source code of the app demonstrated in my [interview with Eric
Decanini](https://www.youtube.com/watch?v=X0JNxGay7JY). It uses
[Chaquopy](https://chaquo.com/chaquopy/) to include Python code and libraries in an Android app.

* The [top-level](https://github.com/chaquo/chaquopy-matplotlib/blob/master/build.gradle) and 
  [module-level](https://github.com/chaquo/chaquopy-matplotlib/blob/master/app/build.gradle) 
  build.gradle files contain the Chaquopy configuration, including installing 
  [Matplotlib](https://matplotlib.org/).
* The [MainActivity](https://github.com/chaquo/chaquopy-matplotlib/blob/master/app/src/main/java/com/chaquo/myapplication/MainActivity.kt) 
  inputs two strings from text boxes and passes them to a Python function.
* The [Python code](https://github.com/chaquo/chaquopy-matplotlib/blob/master/app/src/main/python/plot.py)
  parses the strings into lists of numbers, and uses Matplotlib to plot them on a chart.
* The Python function then returns the chart image as a byte array in PNG format, which the
  MainActivity displays in an ImageView.

## Flask server (LAN)

The app starts a small Flask server inside Chaquopy and binds it to `0.0.0.0:8090`.
On a device in the same LAN, access:

- `http://<device-ip>:8090/`
- `http://<device-ip>:8090/health`

Note: the app requests `android.permission.INTERNET` and uses `flask` via Chaquopy.

## Dev Console (Python 热加载)

无需重新编译 APK 即可上传、编辑、执行 Python 代码。

### 方式一：浏览器 Web IDE

1. 在 App 中点击 **Start Flask**
2. 在同一局域网的电脑浏览器打开 `http://<device-ip>:8090/dev`
3. 在网页编辑器中编写 Python 代码，点击 **运行**
4. stdout、stderr、matplotlib 图表均实时显示

也可在 App 内点击 **🐍 Dev Console** 按钮直接打开。

### 方式二：命令行推送脚本

```bash
# 先做 adb 端口转发 (USB 调试时)
adb forward tcp:8090 tcp:8090

# 推送并执行
python tools/push_run.py my_script.py

# 指定设备 IP (局域网)
python tools/push_run.py my_script.py --host 192.168.1.5

# 同时保存到设备
python tools/push_run.py my_script.py --save
```

### API 端点

| 方法 | 路径 | 说明 |
|------|------|------|
| GET  | `/dev` | Web IDE 页面 |
| POST | `/dev/exec` | 执行 Python 代码 (JSON: `{"code":"..."}`) |
| POST | `/dev/upload` | 上传 .py 文件 (multipart) |
| GET  | `/dev/files` | 列出已保存的脚本 |
| GET  | `/dev/files/<name>` | 读取脚本内容 |
| DELETE | `/dev/files/<name>` | 删除脚本 |
| POST | `/dev/run/<name>` | 执行已保存的脚本 |
