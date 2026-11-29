#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::process::{Child, Command};
use std::sync::Mutex;
use tauri::{LogicalSize, Manager, PhysicalPosition, Position, Size, WindowEvent};

struct DaemonProcess(Mutex<Option<Child>>);

// Точные пропорции относительно всего монитора (по скриншоту)
const WIN_X_RATIO: f64 = 0.515; // левый край окна: 51.5% ширины экрана
const WIN_Y_RATIO: f64 = 0.025; // верхний край окна: 2.5% высоты экрана
const WIN_W_RATIO: f64 = 0.475; // ширина окна: 47.5% экрана (до 99.0%, центр на 75.25%)

fn get_monitor_logical_bounds(window: &tauri::WebviewWindow) -> (f64, f64, i32, i32) {
    let monitor_opt = window
        .current_monitor()
        .ok()
        .flatten()
        .or_else(|| window.primary_monitor().ok().flatten());

    if let Some(monitor) = monitor_opt {
        let scale = monitor.scale_factor();
        let size = monitor.size();
        let pos = monitor.position();
        return (
            size.width as f64 / scale,
            size.height as f64 / scale,
            pos.x,
            pos.y,
        );
    }
    (1920.0, 1080.0, 0, 0)
}

fn anchored_geometry(window: &tauri::WebviewWindow, desired_h: f64) -> (f64, f64, i32, i32) {
    let (mon_w, mon_h, mon_x, mon_y) = get_monitor_logical_bounds(window);
    let scale = window.scale_factor().unwrap_or(1.0);

    let win_w = (mon_w * WIN_W_RATIO).round();
    let max_h = (mon_h * (1.0 - WIN_Y_RATIO - 0.045)).max(360.0);
    let win_h = desired_h.clamp(340.0, max_h).round();

    let pos_x = mon_x + ((mon_w * WIN_X_RATIO) * scale).round() as i32;
    let pos_y = mon_y + ((mon_h * WIN_Y_RATIO) * scale).round() as i32;

    (win_w, win_h, pos_x, pos_y)
}

#[tauri::command]
fn hud_resize_hint(window: tauri::WebviewWindow, height: f64) -> Result<(), String> {
    let (win_w, win_h, pos_x, pos_y) = anchored_geometry(&window, height);
    let scale = window.scale_factor().unwrap_or(1.0);

    let _ = window.set_position(Position::Physical(PhysicalPosition::new(pos_x, pos_y)));

    if let Ok(cur_phys) = window.outer_size() {
        let cur_w = cur_phys.width as f64 / scale;
        let cur_h = cur_phys.height as f64 / scale;
        if (cur_w - win_w).abs() < 2.0 && (cur_h - win_h).abs() < 2.0 {
            return Ok(());
        }
    }

    window
        .set_size(Size::Logical(LogicalSize::new(win_w, win_h)))
        .map_err(|e| e.to_string())
}

fn spawn_voice_daemon() -> Option<Child> {
    let python_exe = r"C:\OpenJarvis\.venv\Scripts\pythonw.exe";
    let daemon_script = r"C:\OpenJarvis\workspace\jarvis_voice\daemon.py";

    Command::new(python_exe)
        .arg(daemon_script)
        .env("PYTHONUTF8", "1")
        .spawn()
        .ok()
}

fn main() {
    tauri::Builder::default()
        .manage(DaemonProcess(Mutex::new(None)))
        .invoke_handler(tauri::generate_handler![hud_resize_hint])
        .setup(|app| {
            if let Some(window) = app.get_webview_window("hud") {
                let (win_w, win_h, pos_x, pos_y) = anchored_geometry(&window, 380.0);
                let _ = window.set_position(Position::Physical(PhysicalPosition::new(pos_x, pos_y)));
                let _ = window.set_size(Size::Logical(LogicalSize::new(win_w, win_h)));
            }

            if let Some(child) = spawn_voice_daemon() {
                if let Ok(mut guard) = app.state::<DaemonProcess>().0.lock() {
                    *guard = Some(child);
                }
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::Destroyed = event {
                if let Some(state) = window.app_handle().try_state::<DaemonProcess>() {
                    if let Ok(mut guard) = state.0.lock() {
                        if let Some(mut child) = guard.take() {
                            let _ = child.kill();
                        }
                    }
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
