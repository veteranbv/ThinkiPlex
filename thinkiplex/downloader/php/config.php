<?php

// Not $_ENV, which is empty with the php.ini files that PHP comes with.
$clientdate = getenv('CLIENT_DATE');
$cookiedata = getenv('COOKIE_DATA');
$video_download_quality = getenv('VIDEO_DOWNLOAD_QUALITY');
$FFMPEG_PRESENTATION_MERGE_FLAG = getenv('FFMPEG_PRESENTATION_MERGE') !== 'false';
$msg = '';

if($cookiedata == '' || $clientdate == '')
    $msg .= "Cookie data and Client Date not set. Use the ReadMe file first before using this script.\n";
if(!extension_loaded('curl'))
	$msg .= 'Curl not installed or enabled in php.ini\n';
if(!extension_loaded('mbstring'))
	$msg .= 'Mbstring extension not enabled. Remove ; from php.ini config in the line ;extension=mbstring\n';
if(!extension_loaded('openssl'))
	$msg .= 'Openssl not enabled in php.ini\n';
if($msg != '') {
    echo $msg;
    exit(1);
}
