"""
New script to collect data from WeatherUnderground

"""
import requests
import json
import time
import datetime
from openhab import OpenHAB
import os
import configparser
from paho.mqtt.publish import multiple
import ssl
import logging
import sys
import logging.handlers

MAX_RETRIES = 20

log = logging.getLogger()
log.setLevel(logging.INFO)


def setupLogging(logdir):
    print('about to initialise logger')

    logfilename = os.path.join(logdir, 'getbresswu.log')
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

    log.info('logging initialised')
    return 


def getDataFromWU(cfg):
    baseurl = 'https://api.weather.com/v2/pws/observations/current?'
    wukey = cfg['wunderground']['apikey']
    stationid = cfg['wunderground']['stationid']
    url = f'{baseurl}stationId={stationid}&format=json&units=m&apiKey={wukey}&numericPrecision=decimal'
    r = requests.get(url)
    if r.status_code != 200:
        # Not successful. Assume Authentication Error
        log.info(f'Request Status Error: {str(r.status_code)}')
        return False

    log.info('got data from Wunderground')
    data_dict = json.loads(r.text)['observations'][0]
    dtutc = data_dict['obsTimeUtc']
    solrad = data_dict['solarRadiation']
    windir = data_dict['winddir']
    humid = data_dict['humidity']
    uvidx = data_dict['uv']
    evt_time = datetime.datetime.strptime(dtutc, '%Y-%m-%dT%H:%M:%SZ')

    metdata = data_dict['metric']
    temp = metdata['temp']
    heatIndex = metdata['heatIndex']
    dewpt = metdata['dewpt']
    windChill = metdata['windChill']
    windSpeed = metdata['windSpeed']
    windGust = metdata['windGust']
    pressure = metdata['pressure']
    precipRate = metdata['precipRate']
    precipTotal = metdata['precipTotal']
    elev = metdata['elev']
    lati = data_dict['lat']
    lngi = data_dict['lon']

    if temp > 21.1111: # 70F
        feels_like = heatIndex
    elif temp < 16.1111: # 61
        feels_like = windChill
    else:
        feels_like = temp

    log.info(f'{evt_time},{temp}, {feels_like}, {pressure}, {windSpeed}, {windGust},' 
        f'{windir}, {humid}, {uvidx}, {solrad}, {dewpt}, {precipRate},{precipTotal}')

    broker = cfg['mqtt']['mqbroker']
    mqport = int(cfg['mqtt']['mqport'])
    auth = {'username': cfg['mqtt']['mqusername'], 'password': cfg['mqtt']['mqpasswd']}
    if int(mqport) == 8883:
        tls = {'ca_certs':None, 'cert_reqs':ssl.CERT_REQUIRED, 'tls_version':ssl.PROTOCOL_TLS}
    else:
        tls = None

    msgs = []
    msgs.append(('sensors/bresser_wu/outsideTemp', temp, 1, True))
    msgs.append(('sensors/bresser_wu/feels_like', feels_like, 1, True))
    msgs.append(('sensors/bresser_wu/pressure', pressure, 1, True))
    msgs.append(('sensors/bresser_wu/precipTotal', precipTotal, 1, True))
    msgs.append(('sensors/bresser_wu/precipRate', precipRate, 1, True))
    msgs.append(('sensors/bresser_wu/windGust', windGust, 1, True))
    msgs.append(('sensors/bresser_wu/windSpeed', windSpeed, 1, True))
    msgs.append(('sensors/bresser_wu/windDir', windir, 1, True))
    msgs.append(('sensors/bresser_wu/dewPoint', dewpt, 1, True))
    msgs.append(('sensors/bresser_wu/humidity', humid, 1, True))
    msgs.append(('sensors/bresser_wu/UVidx', uvidx, 1, True))
    msgs.append(('sensors/bresser_wu/solarRadiation', solrad, 1, True))

    msgs.append(('sensors/bresser_wu/obsTimeUtc', dtutc, 1, True))
    msgs.append(('sensors/bresser_wu/lat', lati, 1, True))
    msgs.append(('sensors/bresser_wu/lng', lngi, 1, True))
    msgs.append(('sensors/bresser_wu/ele', elev, 1, True))

    client_id = 'bresser_wu'
    multiple(msgs=msgs, hostname=broker, port=int(mqport), client_id=client_id, keepalive=60, auth=auth, tls=tls)
    log.info('Done')
    return True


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
    log.info('===========')
    log.info('Starting...')

    runme = True
    while runme is True:
        timenext = datetime.datetime.now(tz=datetime.timezone.utc).timestamp() + 60
        getDataFromWU(cfg)
        if os.path.isfile(stopfile):
            log.info('Exiting...')
            os.remove(stopfile)
            runme = False
            break
        timenow = datetime.datetime.now(tz=datetime.timezone.utc).timestamp()
        sleeptime = timenext - timenow
        log.info('sleeping')
        time.sleep(sleeptime)
