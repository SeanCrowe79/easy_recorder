import asyncio
import os
import subprocess
import time
import argparse
from shazamio import Shazam
import wave
import numpy as np
import logging

# Configure logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')

class RadioRecorder:
    def __init__(self, frequency, output_dir="recorded_songs", sample_rate=44100, chunk_duration=10):
        self.frequency = frequency
        self.output_dir = output_dir
        self.sample_rate = sample_rate
        self.chunk_duration = chunk_duration
        self.chunk_size = sample_rate * chunk_duration * 2 # 16-bit audio (2 bytes per sample)
        self.shazam = Shazam()
        self.current_song = None
        self.song_buffer = []
        self.is_recording = False
        
        # Create output directory if it doesn't exist
        if not os.path.exists(self.output_dir):
            os.makedirs(self.output_dir)
            
    async def identify_song(self, audio_data):
        """Identify the song using Shazam API"""
        try:
            # Save temporary chunk for Shazam
            temp_file = "temp_chunk.wav"
            self._save_wav(temp_file, audio_data)
            
            out = await self.shazam.recognize(temp_file)
            
            if os.path.exists(temp_file):
                os.remove(temp_file)
                
            if 'track' in out:
                title = out['track']['title']
                artist = out['track']['subtitle']
                return f"{artist} - {title}"
            return None
        except Exception as e:
            logging.error(f"Error identifying song: {e}")
            return None

    def _save_wav(self, filename, audio_data):
        """Save raw audio data to a WAV file"""
        with wave.open(filename, 'wb') as wf:
            wf.setnchannels(1) # Mono
            wf.setsampwidth(2) # 16-bit
            wf.setframerate(self.sample_rate)
            wf.writeframes(audio_data)

    def _sanitize_filename(self, filename):
        """Remove invalid characters from filename"""
        invalid_chars = '<>:"/\\|?*'
        for char in invalid_chars:
            filename = filename.replace(char, '_')
        return filename

    async def process_audio_stream(self):
        """Process the audio stream from rtl_fm"""
        # Command to run rtl_fm and pipe output to sox for resampling
        # rtl_fm outputs raw 16-bit signed integer PCM
        rtl_cmd = [
            'rtl_fm',
            '-f', str(self.frequency),
            '-M', 'fm',
            '-s', '170k', # Sample rate for FM
            '-A', 'fast',
            '-r', str(self.sample_rate), # Resample to target rate
            '-l', '0',
            '-E', 'deemp',
            '-'
        ]

        logging.info(f"Starting RTL-SDR on frequency {self.frequency}...")
        
        try:
            process = subprocess.Popen(
                rtl_cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL
            )

            buffer = b''
            
            while True:
                # Read a chunk of audio
                chunk = process.stdout.read(self.chunk_size)
                if not chunk:
                    break
                    
                buffer += chunk
                
                # When we have enough data for a chunk
                if len(buffer) >= self.chunk_size:
                    current_chunk = buffer[:self.chunk_size]
                    buffer = buffer[self.chunk_size:]
                    
                    # Identify the song asynchronously
                    song_name = await self.identify_song(current_chunk)
                    
                    if song_name:
                        if song_name != self.current_song:
                            # New song detected
                            if self.is_recording and self.current_song:
                                # Save the previous song
                                self.save_current_song()
                            
                            logging.info(f"New song detected: {song_name}")
                            self.current_song = song_name
                            self.song_buffer = [current_chunk]
                            self.is_recording = True
                        else:
                            # Same song, append to buffer
                            if self.is_recording:
                                self.song_buffer.append(current_chunk)
                    else:
                        # No song identified (commercials, DJ talking, etc.)
                        if self.is_recording and self.current_song:
                            # Save the song that just ended
                            self.save_current_song()
                            self.current_song = None
                            self.is_recording = False
                            self.song_buffer = []
                            logging.info("Song ended or unidentified audio.")

        except KeyboardInterrupt:
            logging.info("Stopping recording...")
            if self.is_recording and self.current_song:
                self.save_current_song()
        finally:
            if 'process' in locals():
                process.terminate()

    def save_current_song(self):
        """Save the buffered audio as a WAV file"""
        if not self.song_buffer or not self.current_song:
            return
            
        safe_name = self._sanitize_filename(self.current_song)
        filename = os.path.join(self.output_dir, f"{safe_name}.wav")
        
        # Combine all chunks
        full_audio = b''.join(self.song_buffer)
        
        logging.info(f"Saving song to {filename}...")
        self._save_wav(filename, full_audio)
        
        # Clear buffer
        self.song_buffer = []

async def main():
    parser = argparse.ArgumentParser(description="Record and identify songs from RTL-SDR")
    parser.add_argument("frequency", help="FM frequency to tune to (e.g., 97.3M)", type=str)
    parser.add_argument("--dir", help="Output directory for saved songs", default="recorded_songs", type=str)
    
    args = parser.parse_args()
    
    # Convert frequency string to Hz if it has 'M' suffix
    freq = args.frequency
    if freq.lower().endswith('m'):
        freq = str(float(freq[:-1]) * 1000000)
        
    recorder = RadioRecorder(freq, output_dir=args.dir)
    await recorder.process_audio_stream()

if __name__ == "__main__":
    asyncio.run(main())
