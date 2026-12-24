<?php
// MAIN FUNCTIONS

function init_course($datas)
{
    global $pwd, $root_project_dir, $target_dir;

    // We're already in the target directory, so no need to change directories
    echo "Working directly in: " . $pwd . PHP_EOL;

    // Create chapter folders and download content
    create_chap_folder($datas);
}

function create_chap_folder($datas)
{
    global $pwd;
    $i = 1;
    foreach ($datas["chapters"] as $data) {
        $chap_folder_name = "$i. " . filter_filename($data["name"]);

        // Create chapter folder safely
        if (!file_exists($chap_folder_name)) {
            mkdir($chap_folder_name, 0777);
        }

        $prev_dir = getcwd();
        chdir($chap_folder_name);
        chapterwise_download($data["content_ids"]);
        chdir($prev_dir);
        $i++;
    }
}

// Say what went wrong. The current item is then not marked as done.
function report_failure($message)
{
    global $failures;
    $failures++;
    echo "Failed: " . $message . PHP_EOL;
}

// Download a chapter. An item that fails leaves the others alone, and the next
// run tries it again.
function chapterwise_download($datas)
{
    global $contentsdata, $download_stats, $failures;
    $names = array_column($contentsdata, 'name', 'id');
    $folder = getcwd();
    $index = 1;
    foreach ($datas as $id) {
        $failures = 0;
        $next = $index + 1;
        try {
            download_contents([$id], $index);
        } catch (Throwable $e) {
            report_failure($e->getMessage());
            $index = $next; // Folder numbers must not depend on what failed.
        }
        chdir($folder);
        if ($failures > 0) {
            $download_stats['failed_items'][] = $names[$id];
        }
    }
}

// Remember an item as done, unless part of it failed.
function finish_item($tracking_file, $tracking_data, $content_hash, $content, $last_modified)
{
    global $download_stats, $failures;
    if ($failures > 0) {
        return;
    }
    $list = isset($tracking_data[$content_hash]) ? 'updated_items' : 'new_items';
    $tracking_data[$content_hash] = [
        'id' => $content["id"],
        'type' => $content["contentable_type"],
        'name' => $content["name"],
        'last_modified' => $last_modified,
        'downloaded_at' => date('Y-m-d H:i:s')
    ];
    // Replace the file in one step, so a stopped run or a full disk cannot damage it.
    $json = json_encode($tracking_data, JSON_PRETTY_PRINT);
    if (file_put_contents($tracking_file . '.tmp', $json) !== strlen($json)
        || !rename($tracking_file . '.tmp', $tracking_file)) {
        report_failure("could not save " . $tracking_file);
        return;
    }
    $download_stats[$list][] = $content["name"];
}

// Ask the course site about one item.
function course_api($path)
{
    global $p;
    $body = query("https://" . $p['host'] . "/api/course_player/v2/" . $path, $status);
    $data = json_decode((string) $body, true);
    if ($status !== 200 || !is_array($data)) {
        throw new RuntimeException("the course site did not return " . $path . " (HTTP status " . $status . ")");
    }
    return $data;
}

function download_contents($datas, &$index)
{
    global $contentsdata, $root_project_dir, $FFMPEG_PRESENTATION_MERGE_FLAG, $video_download_quality;
    global $download_stats, $failures;
    global $pwd; // Add pwd to global variables

    // Initialize tracking data once - store in course directory instead of PHP directory
    $tracking_file = $pwd . "/.download_tracking";
    if (!file_exists($tracking_file)) {
        @mkdir(dirname($tracking_file), 0777, true);
        file_put_contents($tracking_file, "{}");
    }
    $tracking_data = json_decode(file_get_contents($tracking_file), true);
    if (!is_array($tracking_data)) {
        echo "Warning: the tracking file is damaged, so everything is downloaded again." . PHP_EOL;
        $tracking_data = [];
    }

    foreach ($datas as $data) {
        foreach ($contentsdata as $content) {
            if ($content["id"] == $data) {
                // Create a unique content identifier for tracking downloads
                $content_id = $content["id"];
                $content_type = $content["contentable_type"];
                $content_hash = md5($content_id . '_' . $content_type);

                // Without a date there is no way to see a change, so keep the one on file.
                $last_modified = $content['updated_at'] ?? $content['created_at']
                    ?? $tracking_data[$content_hash]['last_modified'] ?? 'unknown';

                // Check if this content has already been downloaded
                $is_new = !isset($tracking_data[$content_hash]);
                $is_updated = isset($tracking_data[$content_hash]) &&
                             isset($tracking_data[$content_hash]['last_modified']) &&
                             $tracking_data[$content_hash]['last_modified'] != $last_modified;

                // Skip if already downloaded and content hasn't changed
                if (!$is_new && !$is_updated) {
                    echo "Skipping " . $content["name"] . " (already downloaded)" . PHP_EOL;
                    $download_stats['skipped_items'][] = $content["name"]; // Track skipped item
                    $index++;
                    continue;
                }

                if ($content["contentable_type"] == "HtmlItem") //For Downloading Notes which are in HTML Unicode Format
                {
                    $fname = $content["slug"].".html";
                    $fname = filter_filename($fname);
                    $dc = $index.'.'.$content["name"].' Text';
                    $dc = trim(filter_filename($dc));

                    // Create directory safely
                    if (!file_exists($dc)) {
                        mkdir($dc, 0777);
                    }

                    $prev_dir = getcwd();
                    chdir($dc);
                    echo "Downloading " . $content["name"] . PHP_EOL;
                    $temp = course_api("html_items/" . $content['contentable']);
                    $temp2 = unicode_decode($temp["html_item"]["html_text"]); //Store Unicode Decoded HTML Code to temp2

                    # Find a string similar to https://platform.thinkific.com/videoproxy/v1/play/*
                    $regex = '/https:\/\/platform.thinkific.com\/videoproxy\/v1\/play\/[a-zA-Z0-9]+/';
                    preg_match_all($regex, $temp2, $matches, PREG_SET_ORDER, 0);
                    $video_set_matches = array_unique($matches, SORT_REGULAR);
                    // print_r($video_set_matches);

                    # Find mp3 files inside source, should contain "https://" "thinkific.com" and ".mp3"
                    $regex = '/https:\/\/[^"]+\.mp3/';
                    preg_match_all($regex, $temp2, $audio_matches, PREG_SET_ORDER, 0);
                    $audio_matches = array_unique($audio_matches, SORT_REGULAR);

                    if (!empty($video_set_matches)) {
                        echo "Found Videoproxy in HTML Item".PHP_EOL;
                        foreach ($video_set_matches as $match) {
                            $video_url = $match[0];
                            video_downloader_videoproxy($video_url, filter_filename($content["name"]), $video_download_quality);
                        }
                    }

                    if (!empty($audio_matches)) {
                        echo "Found Audios in HTML Item".PHP_EOL;
                        foreach ($audio_matches as $match) {
                            $audio_url = $match[0];
                            $audio_name = filter_filename(basename($audio_url));
                            downloadFileChunked($audio_url, $audio_name);
                        }
                    }

                    # Find a string similar to //fast.wistia.net/embed/iframe/*
                    // $regex = '/\/\/fast.wistia.net\/embed\/iframe\/[a-zA-Z0-9]+/';
                    $regex = '/(?:\w+\.)?(wistia\.(?:com|net)|wi\.st)\/(?:medias|embed(?:\/(?:iframe|medias))?)\/([a-zA-Z0-9]+)/';

                    preg_match_all($regex, $temp2, $matches, PREG_SET_ORDER, 0);
                    $first_set_matches = array_unique($matches, SORT_REGULAR);

                    if(!empty($first_set_matches)) {
                        echo "Found Wistia Videos in HTML Item".PHP_EOL;
                        foreach($first_set_matches as $match) {
                            $embed_video_url = $match[0];

                            $wistia_id = explode("/", $embed_video_url);
                            $wistia_id = end($wistia_id);
                            video_downloader_wistia($wistia_id, filter_filename($content["name"]), $video_download_quality);
                        }
                    }

                    $fname = str_replace(" ","-",$fname);
                    $myfile = fopen($fname, "w");
                    fwrite($myfile, $temp2);
                    fclose($myfile);
                    chdir($prev_dir);
                    $index++;

                    finish_item($tracking_file, $tracking_data, $content_hash, $content, $last_modified);
                }

                if ($content["default_lesson_type_label"] == "Multimedia") //Download multimedia type
                {
                    $dc = $index . '. ' . $content["name"] . ' Multimedia';
                    $dc = filter_filename($dc);

                    // Create directory safely
                    if (!file_exists($dc)) {
                        mkdir($dc, 0777);
                    }

                    $prev_dir = getcwd();
                    chdir($dc);
                    echo "Downloading " . $content["name"] . PHP_EOL;
                    $temp = course_api("iframes/" . $content['contentable']);
                    $temp2 = unicode_decode($temp["iframe"]["source_url"]);
                    // file_contents can be external links so if it isn't html, just put the link in the contents of the file instead of downloading it - this if/else statement might not be needed.
                    if ((preg_match("/\b(.md|.html|\/)\b/", $temp2)) !== 0) {
                        $file_contents = file_get_contents($temp2);
                    } else {
                        echo "Not a valid documents, continuing";
                        $file_contents = $temp2;
                    }

                    if(!empty($temp["download_files"])) {
                        foreach($temp["download_files"] as $download_file) {
                            $download_file_name = filter_filename($download_file["label"]);
                            $download_file_url = $download_file["download_url"];
                            downloadFileChunked($download_file_url, $download_file_name);
                        }
                    }

                    $fname = $content["name"] . ".html";
                    $fname = preg_replace("/[^A-Za-z0-9\_\-\. \?]/", '', $fname); //You can name multimedia things that won't fit in a filename
                    $fname = filter_filename($fname);
                    if ($file_contents === false) {
                        report_failure("could not read " . $temp2);
                    } else {
                        file_put_contents($fname, $file_contents);
                    }
                    chdir($prev_dir);
                    $index++;

                    finish_item($tracking_file, $tracking_data, $content_hash, $content, $last_modified);
                }

                if ($content["contentable_type"] == "Lesson") // To download videos
                {
                    $dc = $index . '. ' . $content["name"] . ' Lesson';
                    $dc = filter_filename($dc);

                    // Create directory safely
                    if (!file_exists($dc)) {
                        mkdir($dc, 0777);
                    }

                    $prev_dir = getcwd();
                    chdir($dc);
                    $vname = filter_filename($content['name']);
                    echo "Downloading Video : " . $vname . PHP_EOL;
                    $temp = course_api("lessons/" . $content['contentable']);

                    if(empty($temp["videos"])) {
                        echo "No Lesson Videos found for ".$vname.PHP_EOL;
                    } else {
                        foreach ($temp["videos"] as $video) {
                            if($video["storage_location"] == "wistia") {
                                $wistia_id = $video["identifier"];
                                video_downloader_wistia($wistia_id, $vname, $video_download_quality);
                            } else if($video["storage_location"] == "videoproxy") {
                                $video_url = "https://platform.thinkific.com/videoproxy/v1/play/".$video["identifier"];
                                video_downloader_videoproxy($video_url, $vname, $video_download_quality);
                            } else {
                                echo "Unknown video storage location. Trying Native Method for . ".$vname.PHP_EOL;
                                fdownload($video["url"], $vname);
                            }
                        }
                    }

                    // save page content along with the Video
                    if(!empty($temp["lesson"]["html_text"])) {
                        echo "Saving HTML Text for ".$vname.PHP_EOL;
                        $html_fileName = $vname . ".html";
                        file_put_contents($html_fileName, $temp["lesson"]["html_text"]);
                    }

                    if(!empty($temp["download_files"])) {
                        foreach($temp["download_files"] as $download_file) {
                            $download_file_name = filter_filename($download_file["label"]);
                            $download_file_url = $download_file["download_url"];
                            downloadFileChunked($download_file_url, $download_file_name);
                        }
                    }

                    chdir($prev_dir);
                    $index++;

                    finish_item($tracking_file, $tracking_data, $content_hash, $content, $last_modified);
                }

                if ($content["contentable_type"] == "Quiz") // Download Quiz Questions with Answers
                {
                    echo "Downloading " . $content["name"] . PHP_EOL;
                    // format : "https://".$p['host']."/api/course_player/v2/quizzes/".CONTENTABLE-ID
                    $dc = $index . '. ' . $content["name"] . ' Quiz';
                    $dc = filter_filename($dc);

                    // Create directory safely
                    if (!file_exists($dc)) {
                        mkdir($dc, 0777);
                    }

                    $prev_dir = getcwd();
                    chdir($dc);
                    $fname = filter_filename($content["name"] . " Answers.html");
                    $qname = filter_filename($content["name"] . " Questions.html");
                    $result = course_api("quizzes/" . $content["contentable"]);
                    $file_contents_with_answers = "<h3 style='color: red;'>Answers of this Quiz are marked in RED </h3>";
                    // credited - key in choices arr base64 decode and check if string contains true or false to get option answer.
                    foreach ($result["questions"] as $qs) {
                        $choice = 'A';
                        $file_contents_with_answers = $file_contents_with_answers . ++$qs["position"] . ") " . "<strong>" . unicode_decode($qs["prompt"]) . "</strong>" . "Explanation: " . unicode_decode($qs["text_explanation"]) . "<br><br>";

                        $decoded_prompt = unicode_decode($qs["prompt"]);

                        // $pattern = '/fast.wistia.net\/embed\/iframe\/[a-zA-Z0-9]+/';
                        $pattern = '/(?:\w+\.)?(wistia\.(?:com|net)|wi\.st)\/(?:medias|embed(?:\/(?:iframe|medias))?)\/([a-zA-Z0-9]+)/';
                        preg_match_all($pattern, $decoded_prompt, $matches, PREG_SET_ORDER, 0);
                        $first_set_matches = array_unique($matches, SORT_REGULAR);
                        if(!empty($first_set_matches)) {
                            foreach($first_set_matches as $match) {
                                $embed_video_url = $match[0];
                                $wistia_id = explode("/", $embed_video_url);
                                $wistia_id = end($wistia_id);
                                video_downloader_wistia($wistia_id, "QA Video ".$qs["position"], $video_download_quality);
                            }
                        }

                        $file_contents_with_questions = $file_contents_with_questions . $qs["position"] . ") " . "<strong>" . unicode_decode($qs["prompt"]) . "</strong>" . "<br><br>";
                        foreach ($result["choices"] as $ch) {
                            if ($ch["question_id"] == $qs["id"]) {
                                $ans = base64_decode($ch["credited"]);
                                $ans = preg_replace('/\d/', '', $ans);
                                if ($ans == "true") {
                                    $file_contents_with_questions .= $choice . ") " . unicode_decode($ch["text"]) . "<br>";
                                    $file_contents_with_answers .= "<em style='color: red;'>" . $choice++ . ") " . unicode_decode($ch["text"]) . "</em>";
                                } else {
                                    $file_contents_with_questions .= $choice . ") " . unicode_decode($ch["text"]) . "<br>";
                                    $file_contents_with_answers .= $choice++ . ") " . unicode_decode($ch["text"]) . "<br>";
                                }

                            }
                        }
                    }
                    $myfile = fopen($qname, "w");
                    fwrite($myfile, $file_contents_with_questions);
                    fclose($myfile);

                    $myfile = fopen($fname, "w");
                    fwrite($myfile, $file_contents_with_answers);
                    fclose($myfile);

                    chdir($prev_dir);
                    $index++;

                    finish_item($tracking_file, $tracking_data, $content_hash, $content, $last_modified);
                }

                if ($content["contentable_type"] == "Assignment") // Download assignment
                {

                }

                if ($content["contentable_type"] == "Pdf") // Download PDF
                {
                    echo "Downloading " . $content["name"] . PHP_EOL;
                    // format : "https://".$p['host']."/api/course_player/v2/pdfs/".CONTENTABLE-ID
                    $dc = $index . '. ' . $content["name"];
                    $dc = filter_filename($dc);

                    // Create directory safely
                    if (!file_exists($dc)) {
                        mkdir($dc, 0777);
                    }

                    $prev_dir = getcwd();
                    chdir($dc);

                    $result = course_api("pdfs/" . $content["contentable"]);
                    $pdf_url = $result["pdf"]["url"];
                    $parts = parse_url($pdf_url);
                    $fileName = basename($parts["path"]);
                    $fileName = filter_filename($fileName);
                    downloadFileChunked($pdf_url, $fileName);

                    finish_item($tracking_file, $tracking_data, $content_hash, $content, $last_modified);

                    chdir($prev_dir);
                    $index++;
                }

                if ($content["contentable_type"] == "Download") // Download shared files
                {
                    echo "Downloading " . $content["name"] . PHP_EOL;
                    // format : "https://".$p['host']."/api/course_player/v2/downloads/".CONTENTABLE-ID
                    $dc = $index . '. ' . $content["name"];
                    $dc = filter_filename($dc);

                    // Create directory safely
                    if (!file_exists($dc)) {
                        mkdir($dc, 0777);
                    }

                    $prev_dir = getcwd();
                    chdir($dc);
                    $result = course_api("downloads/" . $content["contentable"]);
                    foreach ($result["download_files"] as $res) {
                        downloadFileChunked($res["download_url"], filter_filename($res["label"]));
                    }

                    finish_item($tracking_file, $tracking_data, $content_hash, $content, $last_modified);

                    chdir($prev_dir);
                    $index++;
                }

                if ($content["contentable_type"] == "Survey") // Download Survey page
                {

                }

                if ($content["contentable_type"] == "Audio") // Download Audios
                {
                    echo "Downloading " . $content["name"] . PHP_EOL;
                    // format : "https://".$p['host']."/api/course_player/v2/audio/".CONTENTABLE-ID
                    $dc = $index . '. ' . $content["name"];
                    $dc = filter_filename($dc);

                    // Create directory safely
                    if (!file_exists($dc)) {
                        mkdir($dc, 0777);
                    }

                    $prev_dir = getcwd();
                    chdir($dc);

                    $result = course_api("audio/" . $content["contentable"]);
                    $audio_url = $result["audio"]["url"];
                    $parts = parse_url($audio_url);
                    $fileName = filter_filename(urldecode(basename($parts["path"])));
                    downloadFileChunked($audio_url, $fileName);

                    finish_item($tracking_file, $tracking_data, $content_hash, $content, $last_modified);

                    chdir($prev_dir);
                    $index++;
                }

                if ($content["contentable_type"] == "Presentation") // Download Presentation PDFs with content audio
                {
                    echo "Downloading " . $content["name"] . PHP_EOL;
                    // format : "https://".$p['host']."/api/course_player/v2/presentations/".CONTENTABLE-ID
                    $dc = $index . '. ' . $content["name"];
                    $dc = filter_filename($dc);

                    // Create directory safely
                    if (!file_exists($dc)) {
                        mkdir($dc, 0777);
                    }

                    $prev_dir = getcwd();
                    chdir($dc);
                    $result = course_api("presentations/" . $content["contentable"]);
                    $pdf_url = $result["presentation"]["source_file_url"];
                    $pdf_name = $result["presentation"]["source_file_name"];
                    $pdf_name = filter_filename($pdf_name);
                    downloadFileChunked($pdf_url, $pdf_name);

                    $MULTIPURPOSE_FLAG = false;
                    exec("ffmpeg -version", $output, $return);
                    if($return == 0){
                        $MULTIPURPOSE_FLAG = true;
                    } else {
                        echo "ffmpeg is not installed. Optionally, install ffmpeg to merge presentation images and audio into a video file.".PHP_EOL;
                    }

                    $merged_video_name = filter_filename($content["contentable"]."-".$content["name"]."-merged.mp4");
                    if(file_exists($merged_video_name) && !$is_updated){
                       $MULTIPURPOSE_FLAG = false;
                       echo "Merged PPT Video already exists. Skipping. ".$dc.PHP_EOL;
                    }

                    if($MULTIPURPOSE_FLAG == true && $FFMPEG_PRESENTATION_MERGE_FLAG == true){

                        // Download Image and Audio files
                        echo "Downloading Images and Audio files".PHP_EOL;
                        foreach ($result["presentation_items"] as $res) {
                            if ($res["audio_file_url"] != null) {
                                downloadFileChunked("https:".$res["audio_file_url"], filter_filename($res["position"].$res["audio_file_name"]));
                            }

                            if($res["image_file_url"] != null) {
                                downloadFileChunked("https:".$res["image_file_url"], filter_filename($res["position"].$res["image_file_name"]));
                            }
                        }
                        // A video with a slide missing is worse than none: the next run tries again.
                        if ($failures === 0) {
                            merge_presentation($result["presentation_items"], $merged_video_name);
                        }
                    }

                    finish_item($tracking_file, $tracking_data, $content_hash, $content, $last_modified);

                    chdir($prev_dir);
                    $index++;
                }
            }
        }
    }
}

// Merge the images and audio of each slide, then all slides, into one video.
function merge_presentation($slides, $merged_video_name)
{
    global $root_project_dir, $failures;
    $run = function ($cmd) use ($root_project_dir) {
        exec($cmd, $output, $return);
        file_put_contents($root_project_dir."/ffmpeg.log", implode(PHP_EOL, $output), FILE_APPEND);
        if ($return != 0) {
            report_failure("ffmpeg could not run " . $cmd);
        }
    };
    echo "Merging Images and Audio files into a video file".PHP_EOL;
    $videos = [];
    foreach ($slides as $res) {
        if ($res["image_file_url"] != null) {
            $audio_name = filter_filename($res["position"].$res["audio_file_name"]);
            $image_name = filter_filename($res["position"].$res["image_file_name"]);
            $video_name = filter_filename($res["position"]."-slide.mp4");
            // Single quotes aren't working in Windows.
            $cmd = 'ffmpeg -r 1 -loop 1 -y -i "'. $image_name .'" -i "'. $audio_name .'" -c:a copy -r 1 -vcodec libx264 -shortest "'. $video_name . '" -hide_banner -loglevel error';
            // If there is no audio file, then merge only image file with a null audio file of 5 seconds duration
            if($res["audio_file_url"] == null){
                $cmd = 'ffmpeg -r 1 -loop 1 -t 5 -y -i "'. $image_name .'" -f lavfi -i anullsrc -c:a aac -r 1 -vcodec libx264 -shortest "'. $video_name . '" -hide_banner -loglevel error';
            }
            $run($cmd);
            $videos[$res["position"]] = $video_name;

            unlink($image_name);
            if($res["audio_file_url"] != null){
                unlink($audio_name);
            }
        }
    }
    ksort($videos);
    file_put_contents("list.txt", implode(array_map(fn($video) => "file '".$video."'".PHP_EOL, $videos)));
    // Merge under another name, so an existing video is only replaced by a whole one.
    echo "Merging all video files into a single video file".PHP_EOL;
    $partial = '.merged.part.mp4';
    $run('ffmpeg -y -f concat -safe 0 -i list.txt -c copy "'.$partial.'" -hide_banner -loglevel error');
    if ($failures === 0) {
        rename($partial, $merged_video_name);
    }
    foreach ([...$videos, $partial, 'list.txt'] as $file) {
        if (file_exists($file)) {
            unlink($file);
        }
    }
}

// Thinkific's own player host. "videoproxy" lessons are fetched from it.
const THINKIFIC_PLAYER_HOST = 'platform.thinkific.com';
const MAX_REDIRECTS = 10;

// The session headers for a URL, or none. Lessons can link to files on any
// site, so only the course site and Thinkific's player get the cookie and
// client date, and only over https.
function session_headers($url)
{
    global $p, $clientdate, $cookiedata;
    $parts = parse_url($url);
    $host = strtolower($parts['host'] ?? '');
    $trusted = [strtolower($p['host'] ?? ''), THINKIFIC_PLAYER_HOST];
    if ($host === '' || !in_array($host, $trusted, true)
        || strtolower($parts['scheme'] ?? '') !== 'https'
        // Another parser could read a different host out of a URL like this.
        || isset($parts['user'])) {
        return [];
    }
    return [
        'x-thinkific-client-date: ' . $clientdate,
        'cookie: ' . $cookiedata,
    ];
}

// GET a URL. Redirects are followed here, not by curl, so that each host on
// the way is checked before it gets the session headers. With $file, the final
// response is written there. Returns [body or success, HTTP status, error].
function http_get($url, $headers, $options = [], $file = null)
{
    for ($hop = 0; ; $hop++) {
        $process = curl_init(str_replace(' ', '%20', $url));
        if ($file !== null) {
            // Drop the body of the redirect before this one.
            ftruncate($file, 0);
            rewind($file);
            $options[CURLOPT_FILE] = $file;
        }
        curl_setopt_array($process, [
            CURLOPT_HTTPHEADER => array_merge($headers, session_headers($url)),
            CURLOPT_SSL_VERIFYPEER => true,
            CURLOPT_SSL_VERIFYHOST => 2,
            CURLOPT_FOLLOWLOCATION => false,
            CURLOPT_PROTOCOLS => CURLPROTO_HTTPS | CURLPROTO_HTTP,
        ] + $options);
        $result = curl_exec($process);
        $next = curl_getinfo($process, CURLINFO_REDIRECT_URL);
        if (!$next || $hop >= MAX_REDIRECTS) {
            return [$result, curl_getinfo($process, CURLINFO_HTTP_CODE), curl_error($process)];
        }
        $url = $next;
    }
}

function query($url, &$http_status = null)
{
    $headers = [];

    // Add required headers for new Thinkific security
    $headers[] = 'Accept: application/json, text/plain, */*';
    $headers[] = 'Accept-Encoding: gzip, deflate, br';
    $headers[] = 'Accept-Language: en-US,en;q=0.9';
    $headers[] = 'Cache-Control: no-cache';
    $headers[] = 'Connection: keep-alive';
    $headers[] = 'DNT: 1';
    $headers[] = 'Pragma: no-cache';
    $headers[] = 'Sec-Fetch-Dest: empty';
    $headers[] = 'Sec-Fetch-Mode: cors';
    $headers[] = 'Sec-Fetch-Site: same-origin';
    $headers[] = 'User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36';
    $headers[] = 'sec-ch-ua: "Not(A:Brand";v="99", "Google Chrome";v="133", "Chromium";v="133"';
    $headers[] = 'sec-ch-ua-mobile: ?0';
    $headers[] = 'sec-ch-ua-platform: "macOS"';

    // Parse URL to get the host for referer
    $parsed_url = parse_url($url);
    $base_url = $parsed_url['scheme'] . '://' . $parsed_url['host'];

    [$return, $http_status, $error] = http_get($url, $headers, [
        CURLOPT_ENCODING => 'gzip,deflate,br',
        CURLOPT_REFERER => $base_url,
        CURLOPT_TIMEOUT => 60,
        CURLOPT_RETURNTRANSFER => true,
    ]);

    // Debug information
    if ($http_status !== 200) {
        echo "HTTP Status: " . $http_status . PHP_EOL;
        echo "URL: " . $url . PHP_EOL;
        echo "Response: " . $return . PHP_EOL;
        if ($error !== '') {
            echo "Error: " . $error . PHP_EOL;
        }
    }

    return $return;
}

function fdownload($url, $file_name = null)
{
    $referer = '';
    $headers[] = 'Accept-Encoding: gzip, deflate, br';
    $headers[] = 'Sec-Fetch-Mode: cors';
    $headers[] = 'Sec-Fetch-Site: same-origin';
    $headers[] = 'x-requested-with: XMLHttpRequest';
    $headers = array_merge($headers, session_headers($url));
    $useragent = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/78.0.3904.70 Safari/537.36';
    $process = curl_init($url);
    curl_setopt($process, CURLOPT_POST, 0);
    curl_setopt($process, CURLOPT_HTTPHEADER, $headers);
    curl_setopt($process, CURLOPT_HEADER, 1);
    curl_setopt($process, CURLOPT_USERAGENT, $useragent);
    curl_setopt($process, CURLOPT_ENCODING, 'gzip,deflate,br');
    curl_setopt($process, CURLOPT_SSL_VERIFYPEER, true);
    curl_setopt($process, CURLOPT_SSL_VERIFYHOST, 2);
    curl_setopt($process, CURLOPT_REFERER, $referer);
    curl_setopt($process, CURLOPT_TIMEOUT, 60);
    curl_setopt($process, CURLOPT_RETURNTRANSFER, 1);
    curl_setopt($process, CURLOPT_FOLLOWLOCATION, 0);
    $return = curl_exec($process);
    curl_close($process);

    $headers = [];
    $output = rtrim($return);
    $data = explode("\n", $return);
    $headers['status'] = $data[0];
    array_shift($data);
    foreach ($data as $part) {
        $middle = explode(":", $part, 2);
        if (!isset($middle[1])) {$middle[1] = null;}
        $headers[trim($middle[0])] = trim($middle[1]);
    }
    $durl = $headers["Location"] ?? $headers["location"] ?? null;
    if (!$durl) {
        report_failure("no download link from " . $url . " (" . trim($headers['status']) . ")");
        return;
    }
    $path = parse_url($durl);
    echo $durl . PHP_EOL;
    $p = explode("/", $path["path"]);
    $fname = end($p);

    parse_str($path["query"], $out);
    if (isset($out["filename"])) {
        $fname = $out["filename"];
    }

    // Overwrite filename if provided
    if($file_name){
        $fname = $file_name.".".pathinfo($fname, PATHINFO_EXTENSION);
    }

    $fname = filter_filename($fname);
    echo $fname . PHP_EOL;
    downloadFileChunked($durl, $fname);
}

// Save a URL under $dstName. The file gets its name only once it is complete,
// so a failed or stopped download never looks like a finished one.
function downloadFileChunked($srcUrl, $dstName)
{
    global $saved_files; // Path to URL, for what this run saved.
    $parts = pathinfo($dstName);
    $extension = isset($parts['extension']) ? '.' . $parts['extension'] : '';
    $name = $dstName;
    // Files of one item can share a name. Number them instead of losing one.
    for ($copy = 2; isset($saved_files[getcwd() . '/' . $name]); $copy++) {
        if ($saved_files[getcwd() . '/' . $name] === $srcUrl) {
            return;
        }
        $name = $parts['filename'] . '-' . $copy . $extension;
    }
    $headers = [
        'Accept-Encoding: gzip, deflate, br',
        'Sec-Fetch-Mode: cors',
        'Sec-Fetch-Site: cross-site',
        'x-requested-with: XMLHttpRequest',
        'User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/78.0.3904.70 Safari/537.36',
    ];
    $partial = '.download.part';
    $fp = fopen($partial, 'w');
    // Media can take hours, so the limit is on silence, not on the total time.
    [$ok, $status, $error] = http_get((string) $srcUrl, $headers, [
        CURLOPT_CONNECTTIMEOUT => 60,
        CURLOPT_LOW_SPEED_LIMIT => 1,
        CURLOPT_LOW_SPEED_TIME => 60,
    ], $fp);
    $ok = fclose($fp) && $ok && $status === 200;
    if (!$ok || !rename($partial, $name)) {
        unlink($partial);
        report_failure("could not download " . $name . " (HTTP status " . $status . ") " . $error);
        return;
    }
    $saved_files[getcwd() . '/' . $name] = $srcUrl;
}
