#!/bin/bash

# copyright Mark McIntyre, 2023-

import time
import datetime
import os
import sys
import pymysql
import logging
import logging.handlers
import configparser
import ssl
from paho.mqtt.publish import multiple

from bme280 import bme280, bme280_i2c


log = logging.getLogger()
log.setLevel(logging.INFO)


def setupLogging(logdir):
    print('about to initialise logger')

    logfilename = os.path.join(logdir, 'bmp280.log')
    handler = logging.handlers.TimedRotatingFileHandler(logfilename, when='midnight', interval=1) 
    handler.setLevel(logging.INFO)
    formatter = logging.Formatter(fmt='%(asctime)s-%(levelname)s-%(module)s-line:%(lineno)d - %(message)s', 
        datefmt='%Y/%m/%d %H:%M:%S')
    handler.setFormatter(formatter)
    log.addHandler(handler)

    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.WARNING)
    formatter = logging.Formatter(fmt='%(asctime)s-%(levelname)s-%(module)s-line:%(lineno)d - %(message)s', 
        datefmt='%Y/%m/%d %H:%M:%S')
    ch.setFormatter(formatter)
    log.addHandler(ch)
    log.setLevel(logging.INFO)

    log.info('===================')
    log.info('logging initialised')
    return 


def postToMySQL(bmpdata, cfg, bkp=False):
    sqldb = cfg['mysql']['sqldb']
    sqluser = cfg['mysql']['sqluser']
    sqlpass = cfg['mysql']['sqlpass']
    sqlserver = cfg['mysql']['backuphost'] if bkp else cfg['mysql']['sqlhost']

    # don't do anything if the SQLserver isn't configured
    if sqlserver == 'NONE':
        return 
    conn = pymysql.connect(host=sqlserver, user=sqluser, password=sqlpass, db=sqldb)
    cur = conn.cursor()
    evtdt = datetime.datetime.strptime(bmpdata['time'], '%Y-%m-%dT%H:%M:%SZ')

    prvtime = (evtdt + datetime.timedelta(days=-2)).strftime('%Y-%m-%dT%H:%M:%SZ')
    result = cur.execute('select press_rel, apressure from wh1080data where press_rel is not null ' \
                         f" and time > '{prvtime}' order by time desc limit 1")
    lastdata = cur.fetchone()
    if lastdata:
        # check for unrealistic wind and pressure changes. 
        # pressure change > 30 hPa is very implausible, as is a value outside the range 950-1080
        prevpress = lastdata[0]
        prevapress = lastdata[1]
        pressdiff = abs(bmpdata['press_rel'] - prevpress)
        if bmpdata['press_rel'] < 900 or bmpdata['press_rel'] > 1100 or pressdiff > 30:
            bmpdata['press_rel'] = prevpress
            bmpdata['apressure'] = prevapress

    sql = "INSERT INTO wh1080data (time, timestamp, humidity_in, temp_c_in, press_rel, apressure, year, month, day) "\
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)"
    vals = (bmpdata['time'], evtdt.strftime('%Y-%m-%d %H:%M:%S'), bmpdata['humidity_in'], bmpdata['temp_c_in'],
            bmpdata['press_rel'], bmpdata['apressure'], evtdt.year, evtdt.month, evtdt.day)
    result = cur.execute(sql, vals)

    if result != 1:
        log.info('unable to write to mysql table')
    else:
        log.info(f'wrote {bmpdata} to {sqlserver}')
        
    conn.commit()
    conn.close()
    return


def sendDataToMQTT(data, cfg):
    broker = cfg['mqtt']['mqbroker']
    mqport = int(cfg['mqtt']['mqport'])
    auth = {'username': cfg['mqtt']['mqusername'], 'password': cfg['mqtt']['mqpasswd']}
    if int(mqport) == 8883:
        tls = {'ca_certs':None, 'cert_reqs':ssl.CERT_REQUIRED, 'tls_version':ssl.PROTOCOL_TLS}
    else:
        tls = None

    client_id = 'bmp280'
    msgs = []
    for ele in data:
        topic = f'sensors/bmp280/{ele}'
        msgs.append((topic, data[ele], 1, True))
    multiple(msgs=msgs, hostname=broker, port=int(mqport), client_id=client_id, keepalive=60, auth=auth, tls=tls)        
    return


def getTempPressHum(prvdata = None):
    try:
        data = bme280.read_all()
        humidity, pressure, cTemp = data
        if prvdata:
            if abs(cTemp - prvdata['temp_c_in']) > 10:
                log.info(f'temp diff too big - {cTemp} to {prvdata["temp_c_in"]}')
                cTemp = prvdata['temp_c_in']
        cpressure = correctForAltitude(pressure, cTemp, float(cfg['site']['altitude']))
        now = datetime.datetime.utcnow().isoformat()[:19]+'Z'
        return {'temp_c_in': round(cTemp,4), 'press_rel': round(cpressure,4), 'humidity_in': round(humidity,4), 'time': now, 
                'apressure': round(pressure,4)}
    except:
        log.info('unable to connect to bmp280, check for loose wires')
        return {}


def correctForAltitude(press, temp, alti):
    denom = temp + 273.15 + 0.0065 * alti
    val = (1 - (0.0065 * alti)/denom)
    press_sl = press * pow(val, -5.257)
    return round(press_sl,4)


if __name__ == '__main__':
    # use RawConfigParser in case keys or passwords contain special characters
    cfg = configparser.RawConfigParser()
    here = os.path.split(__file__)[0]
    cfg.read(os.path.join(here, 'config.ini'))

    stopfile = os.path.expanduser(cfg['site']['stopfile'])
    logdir = os.path.expanduser(cfg['site']['logdir'])
    os.makedirs(logdir, exist_ok=True)
    
    setupLogging(logdir)
    if os.path.isfile(stopfile):
        os.remove(stopfile)

    runme = True
    bme280_i2c.set_default_i2c_address(0x76)
    bme280_i2c.set_default_bus(1)
    prvdata = None
    try:
        log.info('setting up the i2c device')
        bme280.setup()
        while runme is True:
            log.info('getting data')
            data = getTempPressHum(prvdata)
            if len(data) > 0:
                log.info('sending to MQ')
                sendDataToMQTT(data, cfg)
                log.info('sending to SQL')
                postToMySQL(data, cfg)
                postToMySQL(data, cfg, bkp=True)
                prvdata = data
                log.info('done, sleeping')
            time.sleep(60)
            if os.path.isfile(stopfile):
                log.info('Exiting...')
                os.remove(stopfile)
                runme = False
                break
    except OSError:
        log.error('unable to connect to bmp280, check wiring')
        print('unable to connect to bmp280, check wiring\n')
