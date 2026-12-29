<?php
set_time_limit(0);
require(__DIR__ . "/config.php");
$pwd = getcwd(); // Current working directory is already the target directory
$root_project_dir = $pwd;
$revision = "Revision 6.4 ~ 27th November 2024";

// Get target directory from environment variable (should match current directory)
$target_dir = getenv('TARGET_DIR');
if (empty($target_dir)) {
	$target_dir = '/app/data';
}

// Verify we're in the target directory
if ($pwd != $target_dir) {
	echo "Warning: Current directory ($pwd) doesn't match target directory ($target_dir). This may cause issues." . PHP_EOL;
}

// Add global variables to track download statistics
$download_stats = [
	'new_items' => [],
	'skipped_items' => [],
	'updated_items' => [],
	'failed_items' => []
];

error_reporting(E_ALL); //Enable error reporting to see any issues
ini_set('display_errors', 1);
echo "THINKIFIC DOWNLOADER".PHP_EOL.$revision.PHP_EOL."Author : SumeetWeb ~ https://github.com/sumeetweb".PHP_EOL."Consider buying me a coffee at : https://www.ko-fi.com/sumeet".PHP_EOL."Want to download only selected videos? Thinki-Parser is available! : https://sumeetweb.github.io/Thinki-Parser/".PHP_EOL;
echo "----------------------------------------------------------".PHP_EOL;
echo "Working directory: " . $pwd . PHP_EOL;
require(__DIR__ . "/include/file.functions.php");
require(__DIR__ . "/include/downloader.functions.php");
require(__DIR__ . "/include/wistia.downloader.php");

// Stop with an exit code that says so. die() with a text would end with 0.
function fail($message) {
	echo "Error: " . $message . PHP_EOL;
	exit(1);
}

// Run.
// If --json, then read from json file.
// Else, download from url.
if(in_array("--json", $argv) && isset($argv[2])) {
	$json = file_get_contents($argv[2]);
	$data = json_decode((string) $json, true);
	if (!isset($data["chapters"], $data["contents"])) {
		fail("this file has no course: " . $argv[2]);
	}
	$p = parse_url((string) getenv('COURSE_LINK')); // The file does not say which site it is from.
	if (empty($p["host"])) {
		fail("the link of this course is not known");
	}
	$contentsdata = $data["contents"];
	init_course($data);
} else if(isset($argv[1])) {
	$url = $argv[1];
	$p = parse_url($url);
	$path = preg_split('#/+#', $p["path"] ?? "", -1, PREG_SPLIT_NO_EMPTY);
	if (empty($p["host"]) || !$path) {
		fail("this is not a link to a course: " . $url);
	}
	// A link to a lesson goes on after the course. Same rule as extract_course_slug() in paths.py.
	$is_take_link = count($path) >= 3 && $path[0] === "courses" && $path[1] === "take";
	$course_id = $is_take_link ? $path[2] : end($path);

	// Build the API URL
	$api_url = "https://" . $p['host'] . "/api/course_player/v2/courses/" . $course_id;
	echo "Fetching course data from: " . $api_url . PHP_EOL;

	// Get course data
	$response = query($api_url, $status);
	$data = json_decode((string) $response, true);
	if ($status !== 200 || !isset($data["chapters"], $data["contents"], $data["course"]["slug"])) {
		$reason = isset($data["error"]) ? json_encode($data["error"]) : "no course in the answer";
		fail("the course site did not return the course (HTTP status " . $status . ", " . $reason . "). Is the cookie still valid?");
	}

	$contentsdata = $data["contents"];
	echo "Fetching Course Contents... Please Wait...".PHP_EOL;

	// Reject ambiguous names before writing anything for this course.
	$course_id = $data["course"]["slug"];
	if (!is_string($course_id) || !preg_match('/\A[\pL\pN_-][\pL\pN_.-]*\z/u', $course_id)
		|| strpos($course_id, '..') !== false || strlen($course_id) > MAX_NAME_BYTES) {
		fail("invalid course slug");
	}

	// Initialize course directory
	init_course($data);

	// Save course data directly in the working directory
	if (file_put_contents($course_id.".json", $response) !== strlen($response)) {
		fail("could not save " . $course_id . ".json");
	}
	echo "Saved course data to: ".$course_id.".json".PHP_EOL;
} else {
	echo "Usage for using course url: php thinkidownloader3.php <course_url>".PHP_EOL;
	echo "Usage for selective download: php thinkidownloader3.php --json <course.json>".PHP_EOL;
	exit(1);
}

display_download_summary();
exit(count($download_stats['failed_items']) > 0 ? 1 : 0);

// Function to display download summary
function display_download_summary() {
	global $download_stats;

	echo PHP_EOL . "=== DOWNLOAD SUMMARY ===" . PHP_EOL;

	if (count($download_stats['new_items']) > 0) {
		echo PHP_EOL . "🆕 NEW ITEMS DOWNLOADED (" . count($download_stats['new_items']) . "):" . PHP_EOL;
		foreach ($download_stats['new_items'] as $item) {
			echo "  • " . $item . PHP_EOL;
		}
	}

	if (count($download_stats['updated_items']) > 0) {
		echo PHP_EOL . "🔄 UPDATED ITEMS (" . count($download_stats['updated_items']) . "):" . PHP_EOL;
		foreach ($download_stats['updated_items'] as $item) {
			echo "  • " . $item . PHP_EOL;
		}
	}

	if (count($download_stats['skipped_items']) > 0) {
		echo PHP_EOL . "⏭️ SKIPPED ITEMS (" . count($download_stats['skipped_items']) . "):" . PHP_EOL;
		echo "  • " . count($download_stats['skipped_items']) . " items were already downloaded and up-to-date" . PHP_EOL;
	}

	if (count($download_stats['failed_items']) > 0) {
		echo PHP_EOL . "❌ FAILED ITEMS (" . count($download_stats['failed_items']) . "), tried again on the next run:" . PHP_EOL;
		foreach ($download_stats['failed_items'] as $item) {
			echo "  • " . $item . PHP_EOL;
		}
	}

	echo PHP_EOL . "Download complete! " .
		 (count($download_stats['new_items']) + count($download_stats['updated_items'])) .
		 " items downloaded, " . count($download_stats['skipped_items']) . " items skipped, " .
		 count($download_stats['failed_items']) . " failed." . PHP_EOL;
}
?>
