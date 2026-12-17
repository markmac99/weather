#!/bin/bash

# copyright Mark McIntyre, 2023-

# install service to republish the WH1080 data on MQ, with some additional derived data

here="$( cd "$(dirname "$0")" >/dev/null 2>&1 ; pwd -P )"
cd $here

if [ -f /etc/systemd/system/maplin2mq.service ] ; then
    sudo systemctl stop maplin2mq
    sudo systemctl disable maplin2mq
    sudo rm /etc/systemd/system/maplin2mq.service
fi 
sudo cp maplin.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable maplin
sudo systemctl start maplin
