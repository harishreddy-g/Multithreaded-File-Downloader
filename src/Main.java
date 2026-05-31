package src;

import src.manager.DownloadManager;

public class Main {

        public static void main(String[] args) {

                String url = "https://www.soundhelix.com/examples/mp3/SoundHelix-Song-1.mp3";

                int numberOfThreads = 5;
                String outputFileName = "final_audio.mp3";

                DownloadManager manager = new DownloadManager(
                                url,
                                numberOfThreads,
                                outputFileName);

                manager.startDownload();
        }
}