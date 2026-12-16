#! /usr/bin/python3

import sys
import os
import subprocess
import time
import errno
import dbus
import socket
from urllib.parse import quote

bus = dbus.SystemBus()

device_id = 'CLS:PRINTER;CMD:EPSON;DES:Thermal Printer;MFG:Phomemo;MDL:'
def scan_bluetooth():
    try:
        bluez = bus.get_object('org.bluez', '/')
    except dbus.exceptions.DBusException:
        print("WARNING: no bluetooth interface", file=sys.stderr)
        return

    manager = dbus.Interface(bluez, 'org.freedesktop.DBus.ObjectManager')

    objects = manager.GetManagedObjects()

    for path, interfaces in objects.items():
        if 'org.bluez.Device1' not in interfaces.keys():
            continue

        properties = interfaces['org.bluez.Device1']

        try:
            name = properties['Name']
        except KeyError:
            continue

        if (name.startswith('Mr.in')):
            model = name[6:]
        elif (name == 'T02'):
            model = name
        elif (name.startswith('M832')):
            model = 'M832'
        else:
            continue

        address = properties['Address']
        device_uri = 'phomemo://' + address[0:2:]+address[3:5:]+address[6:8:]+address[9:11:]+address[12:14:]+address[15:17:]
        device_make_and_model = 'Phomemo ' + model

        print('direct ' + device_uri + ' "' + device_make_and_model + '" "' +
              device_make_and_model + ' bluetooth ' + address + '" "' + device_id + model + ' (BT);"')

class find_class(object):
    def __init__(self, class_):
        self._class = class_
    def __call__(self, device):
        # first, let's check the device
        if device.bDeviceClass == self._class:
            return True
        # ok, transverse all devices to find an
        # interface that matches our class
        for cfg in device:
            # find_descriptor: what's it?
            intf = usb.util.find_descriptor(
                                        cfg,
                                        bInterfaceClass=self._class
                                )
            if intf is not None:
                return True

        return False

def scan_usb():
    printers = usb.core.find(find_all=1, custom_match=find_class(7), idVendor=0x0493)
    for printer in printers:
            for cfg in printer:
                intf = usb.util.find_descriptor(cfg, bInterfaceClass=7)
                if intf is None:
                    continue
                Interface = intf.bInterfaceNumber
                break
            if printer.idProduct == 0xb002:
                model = 'M02'
            elif printer.idProduct == 0x8760:
                model = 'M110'
            else:
                model = 'Unknown(0x%04x)' % (printer.idProduct)
            usb.util.get_langids(printer)
            SerialNumber = usb.util.get_string(printer, printer.iSerialNumber)
            device_uri = 'usb://%s/%s?serial=%s&interface=%d' % (quote(printer.manufacturer), quote(printer.product), SerialNumber, Interface)
            device_make_and_model = 'Phomemo ' + model
            print('direct ' + device_uri + ' "' + device_make_and_model + '" "' +
              device_make_and_model + ' USB ' + SerialNumber + '" "' + device_id + model + ' (USB);"')


if len(sys.argv) == 1:
    scan_bluetooth()
    try:
        import usb.core
        import usb.util
    except ModuleNotFoundError:
        print("WARNING: Please install python3-usb to support usb-discovery", file=sys.stderr)
        exit(0)
    scan_usb()
    exit(0)

try:
    device_uri = os.environ['DEVICE_URI']
except:
    exit(1)

uri = device_uri.split('://')

if uri[0] != 'phomemo':
    exit(1)

a = uri[1]
bdaddr = a[0:2:] + ':' + a[2:4:] + ':' + a[4:6:] + ':' + a[6:8:] + ':' + a[8:10:] + ':' + a[10:12:]

print('DEBUG: ' + sys.argv[0] +' device ' + bdaddr)

# The M04 family needs paced sends and a long connection hold (see below). Those
# would needlessly slow every other Bluetooth model, so enable them only for M04
# queues, detected from the PPD CUPS gives us for this job.
def is_m04_queue():
    ppd = os.environ.get('PPD')
    if not ppd:
        ppd = '/etc/cups/ppd/%s.ppd' % os.environ.get('PRINTER', '')
    try:
        # Read in binary: PPDs may be Latin-1 (translated NickNames etc.) and a
        # UnicodeDecodeError here would abort the backend for every model. Match
        # the ModelName line so a stray "M04" elsewhere can't misfire the gate.
        with open(ppd, 'rb') as fh:
            for line in fh:
                if line.startswith(b'*ModelName:') and b'M04' in line:
                    return True
    except Exception:
        pass
    return False

m04 = is_m04_queue()

# Only one RFCOMM connection can exist per (device, channel): if another job
# (or blueman, or a print still being sent) holds it, connect() fails with
# EBUSY. Wait for the channel to be released instead of failing the job.
def connect_rfcomm(addr, channel, attempts=20, delay=1.5):
    for attempt in range(1, attempts + 1):
        sock = socket.socket(socket.AF_BLUETOOTH, proto=socket.BTPROTO_RFCOMM)
        try:
            sock.connect((addr, channel))
            return sock
        except OSError as e:
            sock.close()
            if e.errno != errno.EBUSY or attempt == attempts:
                raise
            print('DEBUG: bluetooth channel busy, retrying in %.1fs (%d/%d)' % (delay, attempt, attempts))
            time.sleep(delay)

try:
    print('STATE: +connecting-to-device')
    sock = connect_rfcomm(bdaddr, 1)
    print('STATE: +sending-data')
    # The M04 has a small Bluetooth receive buffer and does not apply back
    # pressure: a large burst overruns it and the tail (including the final feed)
    # is silently dropped. For M04 send in small paced chunks so it can keep up;
    # other models keep the original single-burst writes.
    CHUNK = 256
    sent_total = 0
    with os.fdopen(sys.stdin.fileno(), 'rb', closefd=False) as stdin:
        while True:
            data = stdin.read(8192)
            size = len(data)
            if size == 0:
                break
            if m04:
                for off in range(0, size, CHUNK):
                    sock.sendall(data[off:off + CHUNK])
                    time.sleep(0.02)
            else:
                sock.sendall(data)
            sent_total += size
            print('DEBUG: sent %d' % (size))
except OSError as btErr:
    print("ERROR: Can't open Bluetooth connection: " + str(btErr), file=sys.stderr)
    exit(1)
except socket.error as SockErr:
    print("ERROR: Cannot write data: " + str(SockErr), file=sys.stderr)
    exit(1)
try:
    # we need to wait the printer answer before closing the socket
    # otherwise the print is stopped
    print('STATE: +receiving-data')
    if m04:
        # The M04 buffers the data quickly but prints slowly (~1 KB/s) and stays
        # silent while doing so, so an idle timeout would close far too early and
        # truncate the page. Hold the connection for a time proportional to the
        # amount of data sent, draining any status bytes in the meantime.
        hold = max(8.0, sent_total / 1000.0)
        deadline = time.monotonic() + hold
        print('DEBUG: holding connection %.0fs for print to drain' % hold)
        sock.settimeout(2)
        while time.monotonic() < deadline:
            try:
                received = sock.recv(28)
                if not received:
                    break  # printer closed the connection; nothing left to drain
                print('DEBUG: ' + " 0x".join("%02x" % b for b in received))
            except socket.timeout:
                pass
    else:
        sock.settimeout(8)
        while True:
            received = sock.recv(28)
            print('DEBUG: ' + " 0x".join("%02x" % b for b in received))
except:
    pass
exit(0)
