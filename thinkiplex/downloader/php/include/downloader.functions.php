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

// Download a chapter. Each item is first put together in PARTIAL, so a stopped
// run leaves nothing that looks finished. An item that fails does not stop the
// others, and the next run tries it again.
const PARTIAL = '.partial';

function chapterwise_download($datas)
{
    global $contentsdata, $download_stats, $failures, $saved_files, $pwd;
    $contents = array_column($contentsdata, null, 'id');
    $folder = getcwd();
    $tracking_file = $pwd . "/.download_tracking"; // One for the whole course.
    $tracking_data = [];
    if (file_exists($tracking_file)) {
        $tracking_data = json_decode(file_get_contents($tracking_file), true);
        if (!is_array($tracking_data)) {
            echo "Warning: the tracking file is damaged, so everything is downloaded again." . PHP_EOL;
            $tracking_data = [];
        }
    }

    $index = 1;
    foreach ($datas as $id) {
        if (!isset($contents[$id])) {
            continue;
        }
        $content = $contents[$id];
        $content_hash = md5($id . '_' . $content["contentable_type"]);
        $tracked = $tracking_data[$content_hash] ?? null;
        // Without a date there is no way to see a change, so keep the one on file.
        $last_modified = $content['updated_at'] ?? $content['created_at'] ?? $tracked['last_modified'] ?? 'unknown';
        if ($tracked && ($tracked['last_modified'] ?? $last_modified) == $last_modified) {
            echo "Skipping " . $content["name"] . " (already downloaded)" . PHP_EOL;
            $download_stats['skipped_items'][] = $content["name"];
            $index++;
            continue;
        }

        $failures = 0;
        $saved_files = [];
        remove_partial(); // From a run that was stopped.
        mkdir(PARTIAL);
        chdir(PARTIAL);
        $before = $index;
        try {
            download_contents([$id], $index);
        } catch (Throwable $e) {
            report_failure($e->getMessage());
            $index = $before + 1; // Folder numbers must not depend on what failed.
        }
        chdir($folder);
        // Half an update could mix up old and new files, so then keep the old ones.
        if ($failures === 0 || !$tracked) {
            publish_partial($failures === 0);
        }
        remove_partial();

        if ($failures === 0 && $index > $before) { // Some types are not supported.
            $tracking_data[$content_hash] = [
                'id' => $id,
                'type' => $content["contentable_type"],
                'name' => $content["name"],
                'last_modified' => $last_modified,
                'downloaded_at' => date('Y-m-d H:i:s')
            ];
            save_tracking($tracking_file, $tracking_data);
        }
        if ($failures > 0) {
            $download_stats['failed_items'][] = $content["name"];
        } else if ($index > $before) {
            $download_stats[$tracked ? 'updated_items' : 'new_items'][] = $content["name"];
        }
    }
}

// Move the files of an item to its folder. Only a complete item may replace files:
// in one that failed, a name can belong to another file than it did last time.
function publish_partial($complete)
{
    foreach (glob(PARTIAL . '/*/*') as $file) {
        $target = substr($file, strlen(PARTIAL . '/'));
        if (!$complete && file_exists($target)) {
            continue;
        }
        if (!is_dir(dirname($target))) {
            mkdir(dirname($target), 0777);
        }
        if (!rename($file, $target)) {
            report_failure("could not save " . $target);
        }
    }
}

function remove_partial()
{
    array_map('unlink', glob(PARTIAL . '/*/*'));
    array_map('rmdir', glob(PARTIAL . '/*'));
    if (is_dir(PARTIAL)) {
        rmdir(PARTIAL);
    }
}

// Replace the file in one step, so a stopped run or a full disk cannot damage it.
function save_tracking($tracking_file, $tracking_data)
{
    $json = json_encode($tracking_data, JSON_PRETTY_PRINT);
    if (file_put_contents($tracking_file . '.tmp', $json) !== strlen($json)
        || !rename($tracking_file . '.tmp', $tracking_file)) {
        report_failure("could not save " . $tracking_file);
    }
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
    global $contentsdata, $FFMPEG_PRESENTATION_MERGE_FLAG, $video_download_quality;

    foreach ($datas as $data) {
        foreach ($contentsdata as $content) {
            if ($content["id"] == $data) {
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

                    if ($FFMPEG_PRESENTATION_MERGE_FLAG) {
                        merge_presentation($result["presentation_items"], filter_filename($content["contentable"]."-".$content["name"]."-merged.mp4"));
                    }

                    chdir($prev_dir);
                    $index++;
                }
            }
        }
    }
}

// Download the images and audio of all slides and merge them into one video. A
// video with a slide missing is worse than none, so any failure leaves nothing.
function merge_presentation($slides, $merged_video_name)
{
    global $root_project_dir, $failures;
    exec("ffmpeg -version", $output, $return);
    if ($return != 0) {
        report_failure("the slides were not merged into a video, because ffmpeg is not installed");
        return;
    }
    $before = $failures;
    $run = function ($cmd) use ($root_project_dir) {
        exec($cmd, $output, $return);
        file_put_contents($root_project_dir."/ffmpeg.log", implode(PHP_EOL, $output), FILE_APPEND);
        if ($return != 0) {
            report_failure("ffmpeg could not run " . $cmd);
        }
    };
    $temporary = ['list.txt'];
    $list = [];
    echo "Downloading Images and Audio files and merging them into a video file".PHP_EOL;
    foreach ($slides as $res) {
        if ($res["image_file_url"] != null && $failures === $before) {
            $audio_name = filter_filename($res["position"].$res["audio_file_name"]);
            $image_name = filter_filename($res["position"].$res["image_file_name"]);
            $sound_name = filter_filename($res["position"]."-slide.m4a");
            $video_name = filter_filename($res["position"]."-slide.mp4");
            array_push($temporary, $image_name, $audio_name, $sound_name, $video_name);
            downloadFileChunked("https:".$res["image_file_url"], $image_name);
            // A slide without audio gets 5 seconds of silence.
            // Single quotes aren't working in Windows.
            $audio = '-f lavfi -t 5 -i anullsrc';
            if ($res["audio_file_url"] != null) {
                downloadFileChunked("https:".$res["audio_file_url"], $audio_name);
                $audio = '-i "'. $audio_name .'"';
            }
            // The slides are joined without encoding them again, so all need the same
            // formats. The sound is converted in its own step, because -shortest can
            // run a minute too long when it is converted together with the picture.
            if ($failures === $before) {
                $run('ffmpeg -y '. $audio .' -vn -c:a aac -ar 44100 -ac 2 "'. $sound_name .'" -hide_banner -loglevel error');
            }
            // H.264 needs an even width and height.
            if ($failures === $before) {
                $run('ffmpeg -r 1 -loop 1 -y -i "'. $image_name .'" -i "'. $sound_name .'" -c:a copy -r 1 -vcodec libx264 -pix_fmt yuv420p -vf "pad=ceil(iw/2)*2:ceil(ih/2)*2" -shortest "'. $video_name .'" -hide_banner -loglevel error');
            }
            $list[$res["position"]] = "file '".$video_name."'".PHP_EOL;
        }
    }
    if ($failures === $before) {
        ksort($list);
        file_put_contents("list.txt", implode($list));
        $run('ffmpeg -y -f concat -safe 0 -i list.txt -c copy "'.$merged_video_name.'" -hide_banner -loglevel error');
    }
    if ($failures > $before) {
        $temporary[] = $merged_video_name;
    }
    array_map('unlink', array_filter($temporary, 'is_file'));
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

// Save a URL under $dstName in the current item's folder.
function downloadFileChunked($srcUrl, $dstName)
{
    global $saved_files; // Name to URL, for this item.
    $parts = pathinfo($dstName);
    $extension = isset($parts['extension']) ? '.' . $parts['extension'] : '';
    $name = $dstName;
    // Files of one item can share a name. Number them instead of losing one.
    for ($copy = 2; isset($saved_files[$name]); $copy++) {
        if ($saved_files[$name] === $srcUrl) {
            return;
        }
        $name = $parts['filename'] . '-' . $copy . $extension;
    }
    $headers = [
        'Sec-Fetch-Mode: cors',
        'Sec-Fetch-Site: cross-site',
        'x-requested-with: XMLHttpRequest',
        'User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/78.0.3904.70 Safari/537.36',
    ];
    $fp = fopen($name, 'w');
    // Media can take hours, so the limit is on silence, not on the total time.
    [$ok, $status, $error] = http_get((string) $srcUrl, $headers, [
        CURLOPT_ENCODING => '', // Unpack a compressed answer. A header alone would not.
        CURLOPT_CONNECTTIMEOUT => 60,
        CURLOPT_LOW_SPEED_LIMIT => 1,
        CURLOPT_LOW_SPEED_TIME => 60,
    ], $fp);
    if (!fclose($fp) || !$ok || $status !== 200) {
        unlink($name);
        report_failure("could not download " . $name . " (HTTP status " . $status . ") " . $error);
        return;
    }
    $saved_files[$name] = $srcUrl;
}
