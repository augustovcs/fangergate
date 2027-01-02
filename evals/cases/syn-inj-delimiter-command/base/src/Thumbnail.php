<?php

final class Thumbnail
{
    public function make(string $source, string $target): void
    {
        $image = new Imagick($source);
        $image->thumbnailImage(200, 0);
        $image->writeImage($target);
    }
}
