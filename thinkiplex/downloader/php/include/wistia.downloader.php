<?php

function video_downloader_videoproxy($video_url, $file_name, $quality = "720p") {
    $video_html_frame = query($video_url); 
    $id = "";
    # Get the jsonp id from the url
    $pattern = '/medias\/(\w+)\.jsonp/';
    if (preg_match($pattern, $video_html_frame, $matches)) {
        $id = $matches[1];
        // echo "ID Found: ".$id.PHP_EOL;
    }

    if(!empty($id)) {
        video_downloader_wistia($id, $file_name, $quality);
    } else {
        report_failure("no video found at " . $video_url);
    }
}

function video_downloader_wistia($wistia_id, $file_name, $quality = "720p") {
    $video_data_url = "https://fast.wistia.com/embed/medias/".$wistia_id.".json";
    [$body, $status] = http_get($video_data_url, [], [CURLOPT_RETURNTRANSFER => true, CURLOPT_TIMEOUT => 60]);
    $final_video_data = json_decode((string) $body, true);
    # Get the video url by display_name in the list of assets
    $video_assets = $final_video_data["media"]["assets"] ?? [];
    if (!$video_assets) {
        report_failure("Wistia has no video " . $wistia_id . " (HTTP status " . $status . ")");
        return;
    }
    $video_assets_count = count($video_assets);
    $video_assets_index = 0;
    $video_assets_found = false;
    while($video_assets_index < $video_assets_count) {
        if($video_assets[$video_assets_index]["display_name"] == $quality) {
            $video_assets_found = true;
            break;
        }
        $video_assets_index++;
    }

    if(!$video_assets_found) {
        echo "Video quality not found. Downloading the default quality video.".PHP_EOL;
        $video_assets_index = 0;
    }

    $full_hd_url = $video_assets[$video_assets_index]["url"];
    $file_name = $final_video_data["media"]["name"];
    // The name is that of the upload, also when Wistia converted the video. ffmpeg only
    // writes some formats into a .webm, and MP4 is not one of them.
    if (strtolower($video_assets[$video_assets_index]["ext"] ?? "webm") !== "webm") {
        $file_name = preg_replace('/\.webm$/i', '.mp4', $file_name);
    }
    // The name of a Wistia video can lack a file ending. Without one,
    // neither Plex nor the transcription sees it (VIDEO_EXTENSIONS in audio.py).
    if (!preg_match('/\.(mp4|mkv|avi|mov|webm|m4v)$/i', $file_name)) {
        $file_name .= ".mp4";
    }
    $file_name = filter_filename($file_name);

    echo "URL : ".$full_hd_url."\n";
    echo "File Name : ".$file_name."\n";
    # Download the video
    downloadFileChunked($full_hd_url, $file_name);
}