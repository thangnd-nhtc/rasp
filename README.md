# Raspberry Pi WiFi Fallback AP Service

Service này chạy liên tục trên Raspberry Pi:

- Nếu Pi có WiFi/internet: tắt AP cấu hình.
- Nếu Pi mất WiFi: tự phát AP `Pi-Setup` mật khẩu `12345678`.
- Dùng điện thoại/laptop kết nối AP, mở `http://10.42.0.1:8080` để nhập WiFi mới.
- Kết nối thành công thì AP tự tắt, Pi quay lại WiFi bình thường.

## Yêu cầu

Raspberry Pi OS có NetworkManager và Python 3.

```bash
sudo apt update
sudo apt install -y network-manager python3
sudo raspi-config
```

Trong `raspi-config`, nếu đang dùng `dhcpcd`/`wpa_supplicant` cũ thì chuyển sang NetworkManager nếu bản OS hỗ trợ.

Kiểm tra:

```bash
nmcli device status
```

## Cài đặt

Copy file lên Raspberry Pi:

```bash
sudo mkdir -p /opt/wifi-fallback
sudo cp wifi_fallback_ap_service.py /opt/wifi-fallback/
sudo cp wifi-fallback-ap.service /etc/systemd/system/
sudo chmod +x /opt/wifi-fallback/wifi_fallback_ap_service.py
sudo systemctl daemon-reload
sudo systemctl enable --now wifi-fallback-ap.service
```

## Xem log

```bash
sudo journalctl -u wifi-fallback-ap.service -f
```

## Đổi tên AP / mật khẩu AP

Sửa file:

```bash
sudo nano /etc/systemd/system/wifi-fallback-ap.service
```

Bỏ comment và đổi 2 dòng:

```ini
Environment=FALLBACK_AP_SSID=Pi-Setup
Environment=FALLBACK_AP_PASSWORD=12345678
```

Sau đó chạy:

```bash
sudo systemctl daemon-reload
sudo systemctl restart wifi-fallback-ap.service
```

> Lưu ý: mật khẩu hotspot WPA cần tối thiểu 8 ký tự.

sudo mkdir -p /opt/wifi-fallback
sudo cp wifi_fallback_ap_service.py /opt/wifi-fallback/
sudo cp wifi-fallback-ap.service /etc/systemd/system/
sudo chmod +x /opt/wifi-fallback/wifi_fallback_ap_service.py

