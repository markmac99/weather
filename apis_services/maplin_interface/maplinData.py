# post some additional values back to MQ

# copyright Mark McIntyre, 2024

import os
import sys
import datetime
import pymysql
import logging
import logging.handlers
from time import sleep
import configparser
from paho.mqtt.publish import multiple
from paho.mqtt import subscribe as mqtt_subscribe
import ssl

from weatherCalcs import dewPoint, windChill, heatIndex


topicroot = 'sensors/rtl_433_2/P32/C0'
topics = ['time','battery_ok','temperature_C','humidity','wind_dir_deg','wind_avg_km_h','wind_max_km_h','rain_mm']
client_id = 'wh1080_aug'

msgcount = 0

jsonmsg = {'time':None, 'model': 'Fineoffset-WHx080', 'subtype': 0, 'id': 251,
           'battery_ok':None,'temperature_C':None,'humidity':None,
           'wind_dir_deg':None,'wind_avg_km_h':None,'wind_max_km_h':None,'rain_mm':None,
           'mic':'CRC'}

log = logging.getLogger()
log.setLevel(logging.INFO)


def setupLogging(logdir):
    print('about to initialise logger')

    logfilename = os.path.join(logdir, 'maplin.log')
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

    log.info('===============================================')
    log.info('application startup')
    log.info('logging initialised')
    return 


def readFromMQ(topic, broker):
    messages = mqtt_subscribe.simple(topic, msg_count=1, hostname=broker)
    return messages.payload.decode()


def getLatestDataFromMQ(cfg):
    subtopics = [
        ['sensors/rtl_433_2/P32/C0/temperature_C', 'float'],
        ['sensors/rtl_433_2/P32/C0/humidity', 'float'],
        ['sensors/rtl_433_2/P32/C0/wind_dir_deg', 'int'],
        ['sensors/rtl_433_2/P32/C0/wind_avg_km_h', 'float'],
        ['sensors/rtl_433_2/P32/C0/wind_max_km_h', 'float'],
        ['sensors/rtl_433_2/P32/C0/rain_mm', 'float'],
        ['sensors/rtl_433_2/P32/C0/time', 'str'],
        ['sensors/rtl_433_2/P32/C0/battery_ok', 'int']           
    ]

    broker = cfg['mqtt']['mqbroker']
    mqport = int(cfg['mqtt']['mqport'])
    auth = {'username': cfg['mqtt']['mqusername'], 'password': cfg['mqtt']['mqpasswd']}
    if int(mqport) == 8883:
        tls = {'ca_certs':None, 'cert_reqs':ssl.CERT_REQUIRED, 'tls_version':ssl.PROTOCOL_TLS}
    else:
        tls = None

    log.info('Getting data from MQ')
    jsonmsg = {}
    for topic in subtopics:
        valname = topic[0].split('/')[-1]
        val = readFromMQ(topic[0], broker)
        if val:
            jsonmsg[valname] = eval(topic[1])(val)

    log.info(f'Processing {jsonmsg}')
    for retry in range(10):
        if postToMySQL(jsonmsg, cfg):
            break
        log.info(f'retrying to write to primary, attempt {retry+1}/10')
        sleep(1)
    for retry in range(10):
        if postToMySQL(jsonmsg, cfg, usebkp=True):
            break
        sleep(1)
        log.info(f'retrying to write to backup, attempt {retry+1}/10')

    # now add extra data to MQ
    pubtopics = ['sensors/rtl_433_2/P32/C0/dew_point', 'sensors/rtl_433_2/P32/C0/feels_like']
    msgs = []

    log.info('calculating the additional data')
    curr_temp = jsonmsg['temperature_C']
    rel_hum = jsonmsg['humidity']
    wind_vel = jsonmsg['wind_avg_km_h']
    dew_point = dewPoint(curr_temp, rel_hum)

    wind_chill = windChill(curr_temp, wind_vel)
    heat_index = heatIndex(curr_temp, rel_hum)
    feels_like = curr_temp
    if wind_chill < curr_temp:
        feels_like = wind_chill
    elif curr_temp > 26 and heat_index > curr_temp:
        feels_like = heat_index

    msgs.append((pubtopics[0], dew_point, 1, True))
    msgs.append((pubtopics[1], feels_like, 1, True))

    log.info(f'Publishing {msgs[0][1]} and {msgs[1][1]}')

    multiple(msgs=msgs, hostname=broker, port=int(mqport), client_id=client_id, keepalive=60, auth=auth, tls=tls)
    log.info('Done')


def postToMySQL(whdata, cfg, usebkp=False):
    sqldb = cfg['mysql']['sqldb']
    sqluser = cfg['mysql']['sqluser']
    sqlpass = cfg['mysql']['sqlpass']
    sqlserver = cfg['mysql']['backuphost'] if usebkp else cfg['mysql']['sqlhost']

    evtdt = datetime.datetime.strptime(whdata['time'], '%Y-%m-%dT%H:%M:%S')

    # don't do anything if the SQLserver isn't configured
    if sqlserver == 'NONE':
        log.warning('sqlserver not configured')
        return True
    try:
        with pymysql.connect(host=sqlserver, user=sqluser, password=sqlpass, database=sqldb, read_timeout=60, write_timeout=60) as conn:
            cur = conn.cursor()
            prvtime = (evtdt + datetime.timedelta(days=-2)).strftime('%Y-%m-%dT%H:%M:%SZ')
            result = cur.execute("select rain_mm, temperature_C, press_rel, apressure, wind_avg_km_h, " \
                                    f"wind_max_km_h from wh1080data where time > '{prvtime}' and temperature_C is not null order by time desc limit 1")
            lastdata = cur.fetchone()

            if 'rainchg' not in whdata:
                whdata['rainchg'] = 0
            if lastdata:
                prevrain = lastdata[0]
                rainchg = whdata['rain_mm'] - prevrain

                # ignore unrealistic changes
                if rainchg > -0.31 and rainchg < 50:
                    whdata['rainchg'] = rainchg

                # check for unrealistic temperature movements    
                prevtempc = lastdata[1]
                if whdata['temperature_C'] > 55 or whdata['temperature_C'] < -30 or abs(prevtempc - whdata['temperature_C']) > 15:
                    whdata['temperature_C'] = prevtempc

                # wind speed change of > 10 kmh is unrealistic
                prevwind = lastdata[4]
                prevgust = lastdata[5]
                winddiff = abs(whdata['wind_avg_km_h'] - prevwind)
                if whdata['wind_avg_km_h'] > 120 or winddiff > 50:
                    whdata['wind_avg_km_h'] = prevwind
                if whdata['wind_max_km_h'] > 170:
                    whdata['wind_max_km_h'] = prevgust
                sql = " INSERT INTO wh1080data (time, battery_ok, temperature_C, humidity,"\
                    "wind_dir_deg, wind_avg_km_h, wind_max_km_h, rain_mm, "\
                    "timestamp, rainchg, year, month, day) "\
                    "VALUES (%s, %s, %s,%s, %s,%s, %s,%s, %s,%s, %s, %s, %s)"

                vals = (evtdt.strftime('%Y-%m-%dT%H:%M:%SZ'), whdata['battery_ok'], whdata['temperature_C'], whdata['humidity'],
                    whdata['wind_dir_deg'], whdata['wind_avg_km_h'], whdata['wind_max_km_h'], whdata['rain_mm'],
                    evtdt.strftime('%Y-%m-%d %H:%M:%S'), whdata['rainchg'], evtdt.year, evtdt.month, evtdt.day)

                result = cur.execute(sql, vals)
                if result != 1:
                    log.info('unable to write to mysql table')
                    retval = False
                else:
                    log.info(f'wrote {whdata} to {sqlserver}')
                    retval = True
            conn.commit()
        
    except Exception as e:
        log.warning(f'unable to connect to sql server {sqlserver}')
        log.warning(f'reason: {e}')
    if conn:
        try:
            conn.close()
        except Exception:
            pass
    return retval 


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

    while(1):
        getLatestDataFromMQ(cfg)
        if os.path.isfile(stopfile):
            log.info('stopping')
            os.remove(stopfile)
            exit(0)
        sleep(60)
